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
    from tigrbl_runtime.executors.packed import PackedPlanExecutor

    model = app.tables["Message"]
    original = PackedPlanExecutor._resolve_program_runner
    executed = []

    def observe(executor, packed, program_id, op):
        runner = original(executor, packed, program_id, op)
        if op.model is not model or op.alias != "create":
            return runner

        async def measured(ctx, **kwargs):
            if kwargs.get("phase") in (None, "HANDLER"):
                executed.append(runner)
            return await runner(ctx, **kwargs)

        return measured

    monkeypatch.setattr(PackedPlanExecutor, "_resolve_program_runner", observe)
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
    assert await app.rpc_call(model, "create", params, db={}) == expected["result"]
    assert seen == [params] * 4
    assert len(executed) == 4
    assert all(runner is executed[0] for runner in executed)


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


@pytest.mark.asyncio
async def test_persistent_session_links_once_and_isolates_each_invocation(
    app, monkeypatch
):
    from tigrbl_runtime.executors.packed import PackedPlanExecutor

    linked = []
    original = PackedPlanExecutor.link_operation

    def link(executor, packed, index):
        runner = original(executor, packed, index)
        linked.append(runner)
        return runner

    monkeypatch.setattr(PackedPlanExecutor, "link_operation", link)
    observed = []
    completed = []
    hooks = app.tables["Message"].hooks.create

    async def capture(ctx):
        observed.append((ctx.temp["hot_ctx"], ctx.payload["id"]))

    async def complete(ctx):
        completed.append(ctx.payload["id"])

    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, capture])
    monkeypatch.setattr(hooks, "POST_RESPONSE", [*hooks.POST_RESPONSE, complete])
    events = [{"type": "websocket.connect"}]
    for i in range(3):
        call = dict(
            jsonrpc="2.0",
            method="Message.create",
            params={"id": str(i), "body": "hi", "thread_id": "alpha"},
        )
        if i != 1:
            call["id"] = i
        events.append(dict(type="websocket.receive", text=json.dumps(call)))
    events.append(dict(type="websocket.disconnect", code=1000))
    pending = iter(events)
    replies = []

    async def receive():
        return next(pending)

    async def send(event):
        if event["type"] == "websocket.send":
            reply = json.loads(event["text"])
            assert completed[-1] == str(reply["id"])
            replies.append(reply)

    await app(
        dict(
            type="websocket",
            scheme="ws",
            path="/ws/realtime",
            headers=[],
            query_string=b"",
            subprotocols=["jsonrpc"],
            http_version="1.1",
        ),
        receive,
        send,
    )
    assert len(linked) == 1 and callable(linked[0])
    assert [reply["result"]["id"] for reply in replies] == ["0", "2"]
    assert completed == [item for _, item in observed] == ["0", "1", "2"]
    assert len({id(hot) for hot, _ in observed}) == 3


@pytest.mark.asyncio
async def test_unlinked_executor_falls_back_without_replaying_operation(
    app, monkeypatch
):
    from tigrbl_runtime.executors.packed import PackedPlanExecutor

    monkeypatch.setattr(PackedPlanExecutor, "link_operation", lambda *args: None)
    observed = []
    hooks = app.tables["Message"].hooks.create

    async def capture(ctx):
        observed.append(ctx.payload["id"])

    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, capture])
    call = dict(
        jsonrpc="2.0",
        method="Message.create",
        id=1,
        params={"id": "fallback", "body": "ok", "thread_id": "alpha"},
    )
    result = await exchange(app, True, call)
    assert result["result"]["id"] == "fallback"
    assert observed == ["fallback"]


@pytest.mark.asyncio
async def test_invalid_decoded_input_does_not_reach_handler_or_repeat(app, monkeypatch):
    hooks = app.tables["Message"].hooks.create
    seen = []

    async def capture(ctx):
        seen.append(ctx.payload["id"])

    monkeypatch.setattr(hooks, "POST_HANDLER", [*hooks.POST_HANDLER, capture])
    batch = [
        dict(jsonrpc="2.0", method="Message.create", params=params, id=i)
        for i, params in enumerate(
            [{"id": "invalid"}, {"id": "valid", "body": "ok", "thread_id": "a"}]
        )
    ]
    bad, good = await exchange(app, True, batch)
    assert bad["id"] == 0 and bad["error"]["code"] == -32602
    assert good["id"] == 1 and good["result"]["id"] == "valid"
    assert seen == ["valid"]


@pytest.mark.asyncio
@pytest.mark.parametrize("joined", [False, True])
async def test_linked_direct_failure_respects_transaction_owner(
    app, monkeypatch, joined
):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite://")
    hooks = app.tables["Message"].hooks.create
    observed = []

    async def fail(ctx):
        observed.append(ctx.owns_tx)
        ctx.db.execute(text("SELECT 1"))
        raise ValueError("linked write failed")

    monkeypatch.setattr(hooks, "POST_HANDLER", [*hooks.POST_HANDLER, fail])
    try:
        with Session(engine) as db:
            if joined:
                db.begin()
            with pytest.raises(Exception, match="linked write failed"):
                await app.rpc_call(
                    app.tables["Message"],
                    "create",
                    {"id": "a", "thread_id": "t", "body": "ok"},
                    db=db,
                )
            assert observed == [not joined]
            assert db.in_transaction() is joined
    finally:
        engine.dispose()
