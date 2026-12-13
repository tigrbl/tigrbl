"""RPC compilation must preserve invocation boundaries across ASGI carriers."""

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest


@pytest.fixture
def ladder(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    # The autouse fixture clears ORM mappings between tests.
    import sys

    monkeypatch.delitem(sys.modules, "tigrbl_execution_ladder", raising=False)
    import tigrbl_execution_ladder

    return tigrbl_execution_ladder


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["rpc", "ws_persistent", "wt_persistent"])
async def test_compiled_rpc_operation_boundaries(ladder, monkeypatch, carrier):
    from tigrbl_atoms.atoms.ingress import route
    from tigrbl_runtime.executors.packed.runner_resolve import _PackedRunnerResolveMixin

    app = ladder.build_app()
    hooks = app.tables["Probe"].hooks.create
    events, identities, decoded, endpoints = [], [], [], []
    resolve = route.resolve_jsonrpc_endpoint_for_path
    compile_runner = _PackedRunnerResolveMixin._resolve_program_compiled_param_runner

    def lookup(*args):
        endpoints.append(args[-1].path)
        return resolve(*args)

    def observe(self, packed, index, op):
        runner = compile_runner(self, packed, index, op)
        if op.alias == "create":
            assert op.tx_scope == "none"
            run = runner.run_decoded

            async def count(*args):
                decoded.append(index)
                return await run(*args)

            runner.run_decoded = count
        return runner

    async def capture(ctx):
        events.append(ctx.phase)
        if ctx.phase == "PRE_HANDLER":
            identities.append((ctx.get("identity") or ctx.temp["identity"]).copy())
        if ctx.phase == "POST_HANDLER":
            assert ctx.temp["storage_log"] == []
            assert ctx.temp["emit_aliases"]["pre"] == []

    monkeypatch.setattr(route, "resolve_jsonrpc_endpoint_for_path", lookup)
    monkeypatch.setattr(
        _PackedRunnerResolveMixin, "_resolve_program_compiled_param_runner", observe
    )
    order = ["PRE_HANDLER", "POST_HANDLER", "POST_COMMIT", "POST_RESPONSE"]
    for phase in order:
        monkeypatch.setattr(hooks, phase, [*getattr(hooks, phase), capture])
    count = 1 if carrier == "rpc" else 3
    await ladder.exchange(app, carrier, count=count)
    assert events == order * count
    assert len(endpoints) == int(carrier == "rpc")
    assert len(decoded) == (count if carrier == "ws_persistent" else 0)
    for key in ("invocation_id", "attempt_id"):
        assert len({item[key] for item in identities}) == count
        assert all(UUID(hex=item[key]).version == 4 for item in identities)


@pytest.mark.asyncio
async def test_optional_transaction_keeps_live_database_and_release():
    from tigrbl_atoms.atoms.sys import commit_tx, start_tx
    from tigrbl_atoms.atoms.sys.phase_db import bind_optional_transaction

    class Context(SimpleNamespace):
        def get(self, name):
            return getattr(self, name, None)

    events = []

    class Database:
        async def begin(self):
            events.append("begin")

        async def commit(self):
            events.append("commit")

    begin = bind_optional_transaction(start_tx._run, begin=True)
    commit = bind_optional_transaction(commit_tx._run, begin=False)
    ctx = Context(temp={}, db=None)
    await begin(ctx)
    assert ctx.temp["__sys_tx_open__"] is False
    ctx.db = Database()
    await begin(ctx)
    ctx.temp["__sys_db_release__"] = lambda: events.append("release")
    await commit(ctx)
    assert events == ["begin", "commit", "release"]
    ctx.db = None
    ctx.temp["__sys_db_release__"] = lambda: events.append("release")
    await commit(ctx)
    assert events[-2:] == ["release", "release"]


def test_bound_reader_enforces_limit_and_recovers(ladder):
    from tigrbl_framing import RecordPlan

    plan = RecordPlan.link(ladder.JsonRpcFramingSpec().record(max_record_bytes=80))
    read = plan.bind_message_reader()
    data = {"jsonrpc": "2.0", "method": "a", "id": 1}
    wire = plan.encode(data)
    with pytest.raises(ValueError):
        read(b" " * 81)
    with pytest.raises(ValueError):
        read(b"{")
    assert read(wire) == plan.reader().feed(wire, final=True)[0]


@pytest.mark.asyncio
async def test_decoded_failure_uses_actual_phase_and_next_record_recovers(
    ladder, monkeypatch
):
    import json
    from tigrbl_runtime.executors import phase_runner

    app = ladder.build_app()
    hooks = app.tables["Probe"].hooks.create
    seen = []
    failed = []
    original = phase_runner.select_error_edge

    def select(name, **kwargs):
        failed.append(name)
        return original(name, **kwargs)

    async def fail_first(ctx):
        seen.append(ctx.phase)
        if len(seen) == 1:
            ctx.phase = "HANDLER"
            raise ValueError("first record")

    monkeypatch.setattr(hooks, "POST_HANDLER", [fail_first])
    monkeypatch.setattr(phase_runner, "select_error_edge", select)
    replies = []

    scope = dict(
        type="websocket",
        scheme="ws",
        path="/ws",
        subprotocols=["jsonrpc"],
        headers=[],
        query_string=b"",
        state={},
    )
    events = iter(
        [
            {"type": "websocket.connect"},
            *(
                dict(
                    type="websocket.receive",
                    text=json.dumps(
                        dict(
                            jsonrpc="2.0",
                            method=ladder.METHOD,
                            params=ladder.DATA,
                            id=i,
                        )
                    ),
                )
                for i in (1, 2)
            ),
            {"type": "websocket.disconnect", "code": 1000},
        ]
    )

    async def receive():
        return next(events)

    async def send(event):
        if event["type"] == "websocket.send":
            replies.append(json.loads(event.get("text") or event["bytes"]))

    await app(scope, receive, send)
    assert "error" in replies[0] and replies[0]["id"] == 1
    assert replies[1]["id"] == 2
    assert failed == ["POST_HANDLER"]
    assert seen == ["POST_HANDLER", "POST_HANDLER"]
    assert replies[1]["result"] == ladder.DATA


def test_bound_identity_tracks_connect_without_leaking_invocation_fields():
    from tigrbl_atoms.atoms.ingress.identity import bind_transport_identity

    scope = {"type": "webtransport", "state": {}}
    snapshot = bind_transport_identity(scope)
    first = snapshot()
    first["attempt_id"] = "local"
    assert "attempt_id" not in snapshot()
    scope["state"]["_tigrbl_transport_identity"] = {
        "transport_session_id": "negotiated"
    }
    assert snapshot() == {"transport_session_id": "negotiated"}


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["rpc", "ws_persistent", "wt_persistent"])
async def test_plain_rpc_reuses_view_and_preserves_lazy_input(
    ladder, monkeypatch, carrier
):
    from tigrbl_atoms.atoms.wire import plain_output
    from tigrbl_atoms.atoms.ingress import binding_inputs
    from tigrbl_runtime.executors.packed import input_extract

    app = ladder.build_app()
    hooks = app.tables["Probe"].hooks.create
    published, prepared = [], []
    original = plain_output.bind

    def bind(view):
        run = original(view)

        def capture(ctx):
            assert ctx.opview is view
            published.append(ctx.temp)
            return run(ctx)

        return capture

    snapshots = []

    async def check_slots(ctx):
        snapshots.append(
            (
                ctx.temp.setdefault("assembled_values", {}),
                ctx.temp["storage_errors"],
                ctx.temp["paired_values"],
                ctx.get("payload"),
            )
        )

    async def prepare(*args, **kwargs):
        prepared.append(args[2].scope_type)
        return await binding_inputs.prepare_request(*args, **kwargs)

    monkeypatch.setattr(plain_output, "bind", bind)
    monkeypatch.setattr(input_extract, "prepare_request", prepare)
    monkeypatch.setattr(hooks, "POST_HANDLER", [check_slots])
    count = 1 if carrier == "rpc" else 3
    await ladder.exchange(app, carrier, count=count)
    assert snapshots == [(ladder.DATA, [], {}, ladder.DATA)] * count
    assert len(published) == count
    assert len({id(temp["emit_aliases"]) for temp in published}) == count
    assert all(temp["schema_out"]["by_field"] == {} for temp in published)
    assert "http" not in prepared and "webtransport" not in prepared


def test_compiled_result_honors_dynamic_masking_and_extras():
    from tigrbl_atoms.atoms.wire import plain_output

    view = SimpleNamespace(
        schema_out=SimpleNamespace(fields=(), by_field={}, expose=()),
        refresh_hints=(),
        paired_index={},
    )
    publish = plain_output.bind(view)
    temp = {
        "schema_out": {
            "fields": ("secret",),
            "expose": ("secret",),
            "by_field": {"secret": {"sensitive": True, "mask_last": 2}},
        },
        "response_extras": {"extra": "added"},
    }
    ctx = SimpleNamespace(temp=temp, opview=view, result={"secret": "abcdef"})
    ctx.response_payload = ctx.result
    publish(ctx)
    assert ctx.result == {"secret": "\u2022" * 4 + "ef", "extra": "added"}
    other = SimpleNamespace(
        temp={
            "emit_aliases": {"pre": [], "post": [], "read": []},
            "response_extras": {},
            "used_returning": True,
        },
        opview=view,
        result={"secret": "abcdef"},
    )
    publish(other)
    assert other.result["secret"] == "abcdef"
    assert other.temp["refresh_demand"] is False
    assert (
        other.temp["refresh_reason"] == "skipped: returning_satisfied or policy=false"
    )


def test_output_fusion_keeps_interleaved_user_step():
    from tigrbl_atoms.atoms.wire import plain_output
    from tigrbl_kernel.packed_access import (
        link_phase_steps,
        DIRECT_INVOKE_RUN_WITH_NONE,
    )

    view = SimpleNamespace(
        schema_out=SimpleNamespace(fields=(), by_field={}, expose=()),
        paired_index={},
        to_stored_transforms={},
        refresh_hints=(),
    )
    op = SimpleNamespace(opview=view)
    steps = [
        ("POST_COMMIT", DIRECT_INVOKE_RUN_WITH_NONE, fn, None, False)
        for fn in plain_output.STEPS
    ]

    def user_step(_, ctx):
        ctx.result = 1

    assert len(next(link_phase_steps(steps, op))[2]) == 1
    steps.insert(
        2, ("POST_COMMIT", DIRECT_INVOKE_RUN_WITH_NONE, user_step, None, False)
    )
    calls = next(link_phase_steps(steps, op))[2]
    assert len(calls) == len(steps)
    assert calls[2][0].func is user_step


@pytest.mark.asyncio
@pytest.mark.parametrize("requires_db", [None, False, True])
async def test_declared_database_requirement(ladder, monkeypatch, requires_db):
    from dataclasses import replace
    from tigrbl_runtime.executors.packed import error_edges

    (spec,) = ladder.Probe.__tigrbl_ops__
    monkeypatch.setattr(
        ladder.Probe, "__tigrbl_ops__", (replace(spec, requires_db=requires_db),)
    )
    app = ladder.build_app()
    mixin = next(
        cls
        for cls in vars(error_edges).values()
        if isinstance(cls, type) and "_resolve_db_acquire" in vars(cls)
    )
    acquired = []
    original = mixin._resolve_db_acquire

    def resolve(self, plan, index, op):
        acquired.append(op.requires_db)
        return original(self, plan, index, op)

    monkeypatch.setattr(mixin, "_resolve_db_acquire", resolve)
    await ladder.exchange(app, "rpc")
    assert acquired == ([] if requires_db is False else [requires_db])


@pytest.mark.asyncio
async def test_unary_emitter_preserves_custom_headers_and_head():
    from tigrbl_atoms.atoms.egress.asgi_send import bind_unary_sender

    model = SimpleNamespace(ops=SimpleNamespace(all=()))
    send_rpc = bind_unary_sender(model, "probe")
    events = []

    async def send(event):
        events.append(event)

    raw = SimpleNamespace(scope={"type": "http", "method": "HEAD"}, send=send)
    for headers in ({}, {"x-hook": "yes"}):
        events.clear()
        tr = {
            "status_code": 200,
            "body": {"jsonrpc": "2.0", "id": 2, "result": 3},
            "headers": headers,
        }
        ctx = SimpleNamespace(
            raw=raw,
            op="probe",
            model=model,
            temp={"egress": {"transport_response": tr}},
        )
        await send_rpc(ctx)
        assert events[1]["body"] == b""
        assert events[0]["headers"] == ([(b"x-hook", b"yes")] if headers else [])
    stream = SimpleNamespace(proto="http.stream")
    model.ops.all = (SimpleNamespace(alias="probe", bindings=(stream,)),)
    assert bind_unary_sender(model, "probe") is None


@pytest.mark.asyncio
async def test_bound_lane_reply_isolated_and_validated(ladder, monkeypatch):
    from tigrbl_atoms.atoms.transport.asgi import _asgi_send

    original = _asgi_send._bound_control_event
    events = []
    bindings = []

    def capture(session, state, message, session_id, payload):
        event = original(session, state, message, session_id, payload)
        if event is not None:
            events.append(event)
            bindings.append(session.streams[str(message["stream_id"])].rpc_reply)
        return event

    monkeypatch.setattr(_asgi_send, "_bound_control_event", capture)
    await ladder.exchange(ladder.build_app(), "wt_persistent", count=3)
    assert len(events) == 3
    assert len({id(event) for event in events}) == 3
    assert len({id(binding) for binding in bindings}) == 1
    assert len({event["data"] for event in events}) == 3


def test_lazy_scratch_preserves_hook_mutations():
    from tigrbl_runtime.executors.ctx.hot_namespaces import _HotTemp

    state = _HotTemp()
    state.defer_defaults({"storage_log": list, "storage_errors": list})
    state["storage_errors"] = ["custom"]
    assert state.setdefault("storage_log", ["wrong"]) == []
    assert state.pop("storage_errors") == ["custom"]
    assert "storage_errors" not in state
    other = _HotTemp()
    other.defer_defaults({"storage_log": list})
    state["storage_log"].append("one")
    assert dict(other) == {"storage_log": []}
    assert other["storage_log"] is not state["storage_log"]
    other.clear()
    assert not other


def test_exact_route_miss_does_not_survive_recompile(monkeypatch):
    from tigrbl_kernel import packed_selectors

    calls = []

    def resolve(packed, method, path, *_):
        calls.append((method, path))
        return packed.index

    monkeypatch.setattr(
        packed_selectors, "resolve_program_id_from_exact_route", resolve
    )
    selectors = packed_selectors.PackedSelectors()
    first = SimpleNamespace(index=-1)
    assert selectors.exact_route(first, "POST", "/rpc") == -1
    assert selectors.exact_route(first, "POST", "/rpc") == -1
    assert selectors.exact_route(SimpleNamespace(index=2), "POST", "/rpc") == 2
    assert len(calls) == 2
