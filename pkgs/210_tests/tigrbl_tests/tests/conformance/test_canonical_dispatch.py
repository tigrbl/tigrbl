"""One execution per operation regardless of JSON-RPC carrier."""

import json
import runpy
import sys
from pathlib import Path

import pytest
from tigrbl_kernel._build import _label_step
from tigrbl_kernel.core import Kernel


@pytest.fixture
def app(monkeypatch):
    example = (
        Path(__file__).resolve().parents[4] / "170_examples/websocket_realtime_ops"
    )
    monkeypatch.syspath_prepend(str(example))
    monkeypatch.delitem(sys.modules, "models", raising=False)
    try:
        application = runpy.run_path(str(example / "app.py"))["build_app"]()
        application.mount_jsonrpc()
        yield application
    finally:
        sys.modules.pop("models", None)


def test_canonical_boundaries_preserve_deliberate_repetitions(app, monkeypatch):
    model = app.tables["Message"]

    async def hook(ctx):
        pass

    hooks = model.hooks.create.PRE_HANDLER
    monkeypatch.setattr(model.hooks.create, "PRE_HANDLER", [*hooks, hook, hook])
    plan = Kernel().compile_plan(app)
    pid = next(
        i
        for i, meta in enumerate(plan.opmeta)
        if meta.model is model and meta.alias == "create"
    )
    packed = plan.packed
    start = packed.op_segment_offsets[pid]
    steps = []
    for sid in packed.op_to_segment_ids[start : start + packed.op_segment_lengths[pid]]:
        pos = packed.segment_offsets[sid]
        steps.extend(
            packed.step_table[x]
            for x in packed.segment_step_ids[pos : pos + packed.segment_lengths[sid]]
        )
    for sequence in (
        [s for group in plan.phase_chains[pid].values() for s in group],
        steps,
    ):
        labels = [_label_step(s, "").split("@")[0] for s in sequence]
        for name in (
            "ingress:ctx_init",
            "ingress:transport_extract",
            "ingress:input_prepare",
            "dispatch:op_resolve",
            "egress:asgi_send",
        ):
            assert labels.count("atom:" + name) == 1, name
        assert sequence.count(hook) == 2


async def exchange(app, ws, payload, *, on_reply=None):
    scope = dict(
        type="websocket" if ws else "http",
        scheme="ws" if ws else "http",
        path="/ws/realtime" if ws else "/rpc",
        query_string=b"",
        headers=[] if ws else [(b"content-type", b"application/json")],
        subprotocols=["jsonrpc"],
        http_version="1.1",
    )
    if not ws:
        scope["method"] = "POST"
    body = json.dumps(payload)
    events = iter(
        [
            {"type": "websocket.connect"},
            {"type": "websocket.receive", "text": body},
            {"type": "websocket.disconnect", "code": 1000},
        ]
        if ws
        else [
            {"type": "http.request", "body": body.encode(), "more_body": False},
            {"type": "http.disconnect"},
        ]
    )
    sent = []

    async def receive():
        return next(events)

    async def send(event):
        sent.append(event)
        if on_reply and event["type"] in {"websocket.send", "http.response.body"}:
            on_reply()

    await app(scope, receive, send)
    replies = [m for m in sent if m["type"] in {"http.response.body", "websocket.send"}]
    assert len(replies) == 1
    return json.loads(replies[0].get("text") or replies[0]["body"])


@pytest.mark.asyncio
async def test_http_and_ws_share_result_and_do_not_reenter_router(app, monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("public RPC redispatch")

    for owner in (app, app.routers["realtime"]):
        monkeypatch.setattr(owner, "rpc_call", forbidden)
    payload = {
        "jsonrpc": "2.0",
        "method": "Message.create",
        "id": 1,
        "params": {"id": "abc", "thread_id": "alpha", "body": "hi"},
    }
    observed = []
    hooks = app.tables["Message"].hooks.create

    async def before(ctx):
        observed.append("before")

    async def after(ctx):
        observed.append("after")

    async def complete(ctx):
        observed.append("complete")

    monkeypatch.setattr(hooks, "POST_RESPONSE", [*hooks.POST_RESPONSE, complete])
    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, before])
    monkeypatch.setattr(hooks, "POST_HANDLER", [*hooks.POST_HANDLER, after])
    Kernel().compile_plan(app)
    http = await exchange(app, False, payload, on_reply=lambda: observed.append("emit"))
    assert observed == ["before", "after", "complete", "emit"]
    observed.clear()
    ws = await exchange(app, True, payload, on_reply=lambda: observed.append("emit"))
    assert observed == ["before", "after", "complete", "emit"]
    assert ws == http
    assert ws["result"] == {**payload["params"], "published": False}


@pytest.mark.asyncio
async def test_batch_reuses_operation_without_duplicate_hooks_or_notification_reply(
    app, monkeypatch
):
    calls = []
    hooks = app.tables["Message"].hooks.create

    async def record(ctx):
        calls.append(ctx.get("payload")["id"])

    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, record])
    Kernel().compile_plan(app)
    items = [
        {
            "jsonrpc": "2.0",
            "method": "Message.create",
            "params": {"id": str(i), "body": "hi", "thread_id": "alpha"},
        }
        for i in range(3)
    ]
    items[0]["id"] = 0
    items[2]["id"] = 2
    # A real operation only exposed on HTTP must not be reachable here.
    assert "read" in app.tables["Message"].ops.by_alias
    items.append({"jsonrpc": "2.0", "method": "Message.read", "id": 3})
    replies = await exchange(app, True, items)
    assert calls == ["0", "1", "2"]
    assert [x["id"] for x in replies] == [0, 2, 3]
    assert replies[-1]["error"]["code"] == -32601


@pytest.mark.asyncio
async def test_webtransport_selects_same_operation(app, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from tigrbl_atoms.atoms.framing import encode_jsonrpc_record
    from tigrbl_core._spec import JsonRpcFramingSpec, WebTransportBindingSpec
    from tigrbl_kernel.utils import _opspecs

    model = app.tables["Message"]
    binding = WebTransportBindingSpec(
        path="/wt",
        profile="bidi_stream",
        inner_framing=JsonRpcFramingSpec(),
        rpc_method="Message.create",
    )
    specs = tuple(
        replace(op, bindings=(*op.bindings, binding)) if op.alias == "create" else op
        for op in _opspecs(model)
    )
    monkeypatch.setattr(model, "opspecs", SimpleNamespace(all=specs), raising=False)
    seen = []

    async def capture(ctx):
        seen.append(ctx.get("payload"))

    hooks = model.hooks.create
    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, capture])
    plan = Kernel().compile_plan(app)
    pid = plan.proto_indices["ws"]["rpc_methods"]["/ws/realtime"]["Message.create"][
        "meta_index"
    ]
    assert plan.proto_indices["webtransport"]["routes"]["/wt"][0]["meta_index"] == pid
    assert (
        plan.proto_indices["http.jsonrpc"]["paths"]["/rpc"]["Message.create"][
            "meta_index"
        ]
        == pid
    )
    params = {"id": "abc", "thread_id": "alpha", "body": "hi"}
    payload = {"jsonrpc": "2.0", "method": "Message.create", "id": 1, "params": params}
    wire = encode_jsonrpc_record(payload)
    scope = {
        "type": "webtransport",
        "scheme": "webtransport",
        "path": "/wt",
        "headers": [],
        "query_string": b"",
        "ext": {
            "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
            "webtransport": {"supports_bidi_streams": True},
        },
    }
    events = iter(
        [
            {"type": "webtransport.connect", "session_id": "s"},
            *[
                {
                    "type": "webtransport.stream.receive",
                    "session_id": "s",
                    "stream_id": "4",
                    "stream_direction": "bidi",
                    "data": data,
                    "more": more,
                }
                for data, more in [(wire[:2], True), (wire[2:], False)]
            ],
            {"type": "webtransport.disconnect", "session_id": "s", "code": 0},
        ]
    )
    sent = []

    async def receive():
        return next(events)

    async def send(event):
        sent.append(event)

    await app(scope, receive, send)
    assert seen == [params], sent
    replies = [e["data"] for e in sent if e["type"] == "webtransport.stream.send"]
    assert len(replies) == 1, sent
    assert int.from_bytes(replies[0][:4], "big") == len(replies[0]) - 4
    expected = {"id": 1, "jsonrpc": "2.0", "result": {**params, "published": False}}
    assert json.loads(replies[0][4:]) == expected
    assert await exchange(app, False, payload) == expected
    assert await exchange(app, True, payload) == expected
    assert seen == [params] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("ws", [False, True])
async def test_single_execution_of_shared_atoms(app, monkeypatch, ws):
    from collections import Counter
    from functools import wraps
    from inspect import iscoroutinefunction

    from tigrbl_atoms.atoms.ingress import ctx_init, input_prepare, transport_extract
    from tigrbl_atoms.atoms.out import masking
    from tigrbl_atoms.atoms.response import negotiate
    from tigrbl_atoms.atoms.schema import collect_in, collect_out

    calls = Counter()

    def instrument(module):
        name = module.__name__.split(".")[-1]
        run = module._run

        @wraps(run)
        def sync(*args, **kwargs):
            calls[name] += 1
            return run(*args, **kwargs)

        @wraps(run)
        async def asynchronous(*args, **kwargs):
            calls[name] += 1
            return await run(*args, **kwargs)

        monkeypatch.setattr(
            module, "_run", asynchronous if iscoroutinefunction(run) else sync
        )

    for module in (
        ctx_init,
        transport_extract,
        input_prepare,
        collect_in,
        collect_out,
        masking,
        negotiate,
    ):
        instrument(module)
    Kernel().compile_plan(app)
    reply = await exchange(
        app,
        ws,
        {
            "jsonrpc": "2.0",
            "method": "Message.create",
            "id": 1,
            "params": {"id": "v", "thread_id": "alpha", "body": "hello"},
        },
    )
    assert reply["result"]["id"] == "v"
    for name in ("ctx_init", "collect_in", "collect_out", "masking", "negotiate"):
        assert calls[name] == 1, calls
    # HTTP may fuse ingress into a specialized parameter runner.
    for name in ("transport_extract", "input_prepare"):
        assert calls[name] == 1 if ws else calls[name] <= 1
