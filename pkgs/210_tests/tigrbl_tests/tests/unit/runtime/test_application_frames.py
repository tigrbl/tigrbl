"""A non-RPC provider must exercise the same message loop and delivery atoms."""

from types import SimpleNamespace

import pytest

from tigrbl_core._spec import framing
from tigrbl_core._spec.serialization import JsonCodecSpec
from tigrbl_framing import FramingRegistry, RecordPlan
from tigrbl_kernel import trace
from tigrbl_kernel.protocol_chains.messages import bind_message_session


class Command(framing.ApplicationFramingSpec):
    pass


def command_plan():
    caps = framing.ApplicationFrameCapabilities("command", supports_batch=True)
    invocation = framing.InvocationFraming(
        selector=lambda obj: obj.get("action"),
        payload=lambda obj: obj["input"],
        correlation=lambda obj: obj.get("tag"),
        expects_reply=lambda obj: "tag" in obj,
        batch=lambda obj: obj.get("commands"),
        result=lambda value, key: {"answer": value, "tag": key},
        error=lambda error, key: {"failed": error, "tag": key},
        failure=lambda reason, obj=None, **kw: {"failed": reason},
    )
    registry = FramingRegistry()
    registry.register_application_framing(
        Command,
        SimpleNamespace(
            CAPABILITIES=caps,
            link=lambda spec: framing.StructuredFraming(
                caps, lambda obj: [obj], lambda obj: obj[0], invocation=invocation
            ),
        ),
    )
    return RecordPlan.link(
        framing.RecordSpec(
            JsonCodecSpec(),
            framing.WholeMessageFramingSpec(),
            application_frame=Command("command"),
        ),
        registry=registry,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [True, False])
async def test_message_session_uses_linked_frame(text):
    plan = command_plan()
    messages = iter(
        [
            {
                "type": "websocket.receive",
                "bytes": plan.encode(
                    {
                        "commands": [
                            {"action": "double", "input": 2, "tag": 0},
                            {"action": "double", "input": 3},
                            {"action": "missing", "tag": 1},
                        ]
                    }
                ),
            },
            {
                "type": "websocket.receive",
                "bytes": plan.encode({"action": "double", "input": 4, "tag": "last"}),
            },
            {"type": "websocket.disconnect"},
        ]
    )
    sent = []
    calls = []

    async def receive():
        return next(messages)

    async def send(event):
        sent.append(event)

    async def invoke(value, *, ctx, **kwargs):
        assert "jsonrpc" not in ctx
        calls.append(value)
        return value * 2

    def resolve(ctx, method, **kwargs):
        if method == "double":
            return int, method, invoke, {"tx_scope": "none", "ack_version": 1}

    session = bind_message_session(
        object(),
        trace=trace,
        resolve=resolve,
        record=plan,
        subprotocol="command",
        text=text,
    )
    await session(
        {
            "scope": {"subprotocols": ["command"]},
            "channel": SimpleNamespace(send=send, receive=receive),
        }
    )
    assert calls == [2, 3, 4]
    assert sent[0] == {"type": "websocket.accept", "subprotocol": "command"}
    decode = plan.bind_message_reader()
    assert [
        decode(event["text"].encode() if text else event["bytes"])
        for event in sent
        if event["type"] == "websocket.send"
    ] == [
        [{"answer": 4, "tag": 0}, {"failed": "unresolved"}],
        {"answer": 8, "tag": "last"},
    ]


def test_unframed_record_is_not_an_invocation():
    plan = RecordPlan.link(
        framing.RecordSpec(JsonCodecSpec(), framing.WholeMessageFramingSpec())
    )
    with pytest.raises(ValueError, match="invocation frame"):
        bind_message_session(
            object(), trace=trace, record=plan, resolve=None, subprotocol=None
        )


@pytest.mark.parametrize("compiled", [False, True])
@pytest.mark.parametrize("field", [None, "tag"])
def test_application_output_does_not_require_rpc_fields(compiled, field):
    from dataclasses import replace
    import asyncio
    from tigrbl_atoms.atoms.egress import application
    from tigrbl_kernel.atom_runs import compile_run

    frame = command_plan().application.invocation
    if field:
        def unexpected(value):
            pytest.fail("mapping projection called the correlation fallback")

        frame = replace(frame, correlation_key=field, correlation=unexpected)
    hot = SimpleNamespace(application_frame=frame, frame_value={"tag": 42})
    hot.frame_value["tag"] = 0
    ctx = SimpleNamespace(temp={"hot_ctx": hot}, result=7, bag={})
    if compiled:
        run = compile_run(
            [("EGRESS_SHAPE", None, [(application.http_shape, False)])], None, None
        )
        asyncio.run(run(ctx))
    else:
        application.http_shape(ctx)
    application.channel(ctx)
    assert ctx.temp["egress"]["channel_payload"] == {"answer": 7, "tag": 0}
    hot.frame_value = {}
    application.channel(ctx)
    assert ctx.temp["egress"]["channel_payload"] is None


def test_bound_endpoint_uses_provider_selector_and_mapping():
    from tigrbl_atoms.atoms.ingress.route import select_frame_operation

    frame = command_plan().application.invocation
    value = {"action": "double", "input": {"n": 5}, "tag": "a"}
    hot = SimpleNamespace(
        ingress_methods={"double": (3, "http.command", "v1:double")},
        endpoint_frame=frame,
        ingress_endpoint="v1",
        parsed_json=value,
        path="/command",
        method="POST",
    )
    ctx = SimpleNamespace(temp={})
    assert select_frame_operation(None, ctx, None, hot, "v1") == 3
    assert hot.application_frame is frame
    assert hot.frame_value is value
    assert hot.route_payload == {"n": 5}
    assert hot.dispatch_binding_selector == "v1:double"
    assert "route_rpc_envelope" not in vars(hot)


@pytest.mark.asyncio
async def test_http_batch_suppresses_unexpected_notification_output():
    from tigrbl_atoms.atoms.ingress.jsonrpc_batch import execute_http_batch

    async def app(scope, receive, send):
        await send({"type": "http.response.body", "body": b"42"})

    item = {"jsonrpc": "2.0", "method": "echo"}
    results = await execute_http_batch(
        SimpleNamespace(app=app), {"type": "http"}, [item, dict(item, id=0)], {}
    )
    assert results == [{"jsonrpc": "2.0", "id": 0, "result": 42}]


@pytest.mark.parametrize("reply", [True, False])
def test_command_identity_reuses_reply_decision(reply):
    from dataclasses import replace
    from tigrbl_atoms.atoms.session.invocation import session_context

    frame = replace(command_plan().application.invocation, expects_reply=lambda _: pytest.fail())
    ctx = session_context(
        frame, {}, 0, None, {"correlation_id": "request"}, reply_required=reply
    )
    assert ("frame_id" in ctx["identity"]) is reply


def test_direct_target_follows_model_rebinding(monkeypatch):
    from importlib import import_module

    rpc = import_module("tigrbl_concrete._mapping.router.rpc")

    class Model:
        pass

    router = SimpleNamespace(tables={"Model": Model})
    monkeypatch.setattr(rpc, "resolve_ops", lambda model: pytest.fail("rebuilt specs"))
    for target in ("create", "update"):
        spec = SimpleNamespace(alias="save", target=target)
        Model.ops = SimpleNamespace(by_alias={"save": (spec,)})
        assert rpc._fallback_resolution(router, "Model", "save").target == target

    class Child(Model):
        pass

    fallback = SimpleNamespace(alias="save", target="replace")
    monkeypatch.setattr(rpc, "resolve_ops", lambda model: (fallback,))
    assert rpc._fallback_resolution(router, Child, "save").target == "replace"
    assert rpc._fallback_resolution(router, Model, "unknown").target == "unknown"
