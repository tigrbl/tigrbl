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
    assert len(decoded) == count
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
    from tigrbl_kernel import program_link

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
    monkeypatch.setattr(program_link, "prepare_request", prepare)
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


@pytest.mark.asyncio
async def test_standard_rpc_emits_without_stream_discovery(ladder, monkeypatch):
    from tigrbl_atoms.atoms.egress import asgi_send

    def unexpected(ctx):
        pytest.fail("standard JSON headers should use the bound unary sender")

    monkeypatch.setattr(asgi_send, "_find_http_stream_binding", unexpected)
    app = ladder.build_app()
    headers = []

    async def observe(scope, receive, send):
        async def capture(event):
            if event["type"] == "http.response.start":
                headers.append(dict(event["headers"]))
            await send(event)

        await app(scope, receive, capture)

    await ladder.exchange(observe, "rpc")
    assert len(headers) == 1
    assert headers[0][b"content-type"] == b"application/json"


@pytest.mark.asyncio
async def test_socket_carrier_and_plain_result_are_actually_used(ladder, monkeypatch):
    from tigrbl_kernel import protocol_chains
    from tigrbl_atoms.atoms.wire import plain_output
    from tigrbl_framing import RecordPlan
    from unittest.mock import Mock

    entered = []
    published = []
    link = protocol_chains.link_carrier

    def observe(handler):
        run = link(handler)

        async def execute(ctx):
            entered.append(ctx)
            await run(ctx)

        return execute

    refresh = plain_output.demand.bind_empty_refresh

    def bind():
        run = refresh()

        def capture(ctx, temp):
            published.append(ctx)
            return run(ctx, temp)

        return capture

    monkeypatch.setattr(protocol_chains, "link_carrier", observe)
    monkeypatch.setattr(plain_output.demand, "bind_empty_refresh", bind)
    app = ladder.build_app()
    with monkeypatch.context() as m:
        for name in ("bind_message_reader", "bind_writer"):
            m.setattr(RecordPlan, name, Mock(side_effect=AssertionError(name)))
        await ladder.exchange(app, "ws_persistent", count=0)
    await ladder.exchange(app, "ws_persistent", count=3)
    assert len(entered) == 2
    assert len(published) == 3
    assert len({id(ctx) for ctx in published}) == 3


def test_webtransport_path_cache_is_bounded_and_plan_local():
    from tigrbl_kernel.webtransport_selection import WebTransportBindings

    def plan():
        return SimpleNamespace(
            _session_bindings={},
            proto_indices={"webtransport": {"routes": {"/wt": []}}},
        )

    first = plan()
    bind = WebTransportBindings.for_path
    cached = bind(first, "/wt")
    assert cached is bind(first, "/wt")
    assert cached is not bind(plan(), "/wt")
    for i in range(20):
        bind(first, f"/missing/{i}")
    assert len(first._session_bindings) == 1


def test_compiled_phase_observes_late_db_and_removal():
    from tigrbl_runtime.executors.ctx.context import _Ctx
    from tigrbl_atoms.atoms.sys.phase_db import (
        enter_compiled_phase,
        DbCapabilities,
        PhaseDb,
    )

    ctx = _Ctx()
    caps = DbCapabilities(False, False, True)
    enter_compiled_phase(ctx, "PRE_HANDLER", caps)
    assert ctx.get("db") is None
    ctx._raw_db = object()
    enter_compiled_phase(ctx, "HANDLER", caps)
    assert isinstance(ctx.db, PhaseDb)
    ctx._raw_db = None
    enter_compiled_phase(ctx, "POST_HANDLER", caps)
    assert ctx.db is None


@pytest.mark.asyncio
async def test_benchmark_stream_boundaries(ladder, monkeypatch):
    import sys

    monkeypatch.delitem(sys.modules, "tigrbl_lifecycle", raising=False)
    monkeypatch.delitem(sys.modules, "tigrbl_owned_streams", raising=False)
    from tigrbl_lifecycle import sample

    app = ladder.build_app()
    empty = await sample(app, "wt_persistent", 0)
    assert set(empty) == {"scope"}
    for separate in (True, False):
        row = await sample(app, "wt_persistent", 3, separate)
        assert row["accept"] <= row["first"] < row["scope"]
        assert row["termination"] >= 0 and row["subsequent"] > 0


@pytest.mark.asyncio
async def test_socket_default_broker_is_lazy_shared_and_cleaned(ladder, monkeypatch):
    import tigrbl_ops_realtime as realtime
    from tigrbl_ops_realtime.ops import _broker
    from unittest.mock import AsyncMock

    created = []
    original = realtime.InMemoryRealtimeBroker

    def create(**kwargs):
        broker = original(**kwargs)
        broker.disconnect_session = AsyncMock(wraps=broker.disconnect_session)
        created.append(broker)
        return broker

    monkeypatch.setattr(realtime, "InMemoryRealtimeBroker", create)
    app = ladder.build_app()
    requested = False

    async def use(ctx):
        if requested:
            assert _broker(ctx) is created[0]

    app.tables["Probe"].hooks.create.PRE_HANDLER = [use]
    await ladder.exchange(app, "ws")
    assert not created
    requested = True
    await ladder.exchange(app, "ws_persistent", count=2)
    await ladder.exchange(app, "ws")
    assert len(created) == 1
    assert created[0].disconnect_session.await_count == 2
    await created[0].close()


def test_plain_output_preserves_custom_mapping_and_response_fallback(monkeypatch):
    from tigrbl_atoms.atoms.wire import plain_output
    from tigrbl_runtime.executors.ctx.context import _Ctx

    class Custom(dict):
        pass

    view = SimpleNamespace(
        schema_out=SimpleNamespace(fields=(), by_field={}, expose=()),
        refresh_hints=(),
        paired_index={},
    )
    seen = []
    monkeypatch.setattr(
        plain_output, "STEPS", (lambda _, ctx: seen.append(ctx.result),)
    )
    publish = plain_output.bind(view)
    ctx = _Ctx()
    ctx.opview = view
    ctx.temp.update(
        emit_aliases={"pre": [], "post": [], "read": []}, response_extras={}
    )
    for value in (
        Custom(answer=1),
        _Ctx._plain_result_type(status_code=200, body=b"data"),
    ):
        ctx.result = value
        publish(ctx)
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_session_ingress_never_selects_a_synthetic_operation(ladder, monkeypatch):
    from tigrbl_runtime.executors.packed.executor import PackedPlanExecutor

    app = ladder.build_app()
    plan = app.runtime.kernel.kernel_plan(app)
    assert ("ws", "/ws") in plan.session_entries
    assert not any(meta.alias.startswith("ws_jsonrpc:") for meta in plan.opmeta)

    def unexpected(*args, **kwargs):
        pytest.fail("empty session reached operation dispatch")

    monkeypatch.setattr(PackedPlanExecutor, "_execute_selected", unexpected)
    await ladder.exchange(app, "ws_persistent", count=0)


@pytest.mark.asyncio
async def test_unobserved_disconnect_skips_channel_and_trace(ladder, monkeypatch):
    from tigrbl_atoms.atoms.transport.asgi import _asgi_context

    app = ladder.build_app()
    seen = []
    receive = _asgi_context.receive_webtransport

    async def capture(env, channel, ctx, *args):
        await receive(env, channel, ctx, *args)
        seen.append(ctx["channel_message"]["type"])

    monkeypatch.setattr(_asgi_context, "receive_webtransport", capture)
    await ladder.exchange(app, "wt_persistent", count=3)
    assert seen == ["webtransport.stream.receive"] * 3
    assert not getattr(app, "_webtransport_trace_snapshots", None)
    app.trace_transport_events = True
    await ladder.exchange(app, "wt")
    assert seen[-1] == "webtransport.disconnect"
    assert app._webtransport_trace_latest[-1]["type"] == "webtransport.close"


@pytest.mark.asyncio
async def test_fast_disconnect_rejects_foreign_session(ladder):
    app = ladder.build_app()

    async def observe(scope, receive, send):
        async def change():
            event = await receive()
            if event["type"] == "webtransport.disconnect":
                event["session_id"] = "foreign"
            return event

        await app(scope, change, send)

    with pytest.raises(ValueError, match="session_id"):
        await ladder.exchange(observe, "wt")


@pytest.mark.asyncio
async def test_secure_socket_serves_ws_rpc_without_synthetic_operation(ladder):
    app = ladder.build_app()

    async def secure(scope, receive, send):
        await app(dict(scope, scheme="wss"), receive, send)

    await ladder.exchange(secure, "ws_persistent", count=2)


def test_secure_session_binding_precedence():
    from tigrbl_kernel.websocket_records import session_entry

    plain, secure = object(), object()
    plan = SimpleNamespace(
        proto_indices={}, session_entries={("ws", "/ws"): plain, ("wss", "/ws"): secure}
    )
    channel = SimpleNamespace(protocol="wss", path="/ws")
    assert session_entry(plan, channel) is secure
    del plan.session_entries["wss", "/ws"]
    plan.proto_indices["wss"] = {"exact": {"/ws": 0}}
    assert session_entry(plan, channel) is None
    channel.protocol = "ws"
    del plan.session_entries["ws", "/ws"]
    plan.session_entries["wss", "/ws"] = secure
    assert session_entry(plan, channel) is None


def test_transport_trace_is_explicit_for_spec_apps(ladder):
    from tigrbl_core._spec import AppSpec

    app = ladder.TigrblApp.from_spec(
        AppSpec(title="Traced", version="1"), trace_transport_events=True
    )
    assert app.trace_transport_events is True


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["rpc", "ws_persistent", "wt_persistent"])
async def test_hook_views_are_stable_and_invocation_local(ladder, monkeypatch, carrier):
    app = ladder.build_app()
    views = []

    async def capture(ctx):
        assert "request" in ctx and "channel" in ctx
        assert ctx.request is ctx["request"] is ctx.get("request")
        assert ctx.channel is ctx["channel"] is ctx.get("channel")
        assert ctx.request is not None and ctx.channel is not None
        views.append((ctx.request, ctx.channel))

    monkeypatch.setattr(app.tables["Probe"].hooks.create, "PRE_HANDLER", [capture])
    count = 1 if carrier == "rpc" else 3
    for _ in range(2):
        await ladder.exchange(app, carrier, count=count)
    assert len(views) == count * 2
    assert views[0][0] is not views[count][0]
    assert views[0][1] is not views[count][1]


def test_link_lifetime_is_bounded_by_plan():
    from tigrbl_kernel.packed_selectors import PackedSelectors

    selectors = PackedSelectors()
    calls = []

    def link(packed, index):
        calls.append((packed, index))
        return object()

    a, b = (SimpleNamespace(packed=object()) for _ in range(2))
    first = selectors.rpc_operation(a, 0, link)
    assert first is selectors.rpc_operation(a, 0, link)
    assert first is not selectors.rpc_operation(b, 0, link)
    assert calls == [(a.packed, 0), (b.packed, 0)]


@pytest.mark.asyncio
async def test_classified_connect_precedes_pending_data_without_requeue():
    from tigrbl_atoms.atoms.transport.webtransport_reader import WebTransportReader

    reader = WebTransportReader()
    connect = {"type": "webtransport.connect"}
    data = {"type": "webtransport.stream.receive", "stream_id": 4}
    reader.pending.append(data)
    seen = []

    async def receive():
        pytest.fail("unexpected second receive")

    async def record(event):
        seen.append(event)

    await reader.receive_unit(receive, record, eager_drain=False, initial_event=connect)
    assert seen == [connect, data]
    assert not reader.pending


def test_bound_result_is_published_once():
    from tigrbl_runtime.executors.ctx.response_state import _ResponseState
    from tigrbl_runtime.executors.phase_runner import _normalize_response

    class Bag(dict):
        writes = 0

        def __setitem__(self, key, value):
            if key == "result":
                self.writes += 1
            super().__setitem__(key, value)

    ctx = Bag(result={"key": "value"}, status_code=200)
    ctx.bag = ctx
    ctx.temp = {}
    ctx["response"] = _ResponseState(ctx)
    _normalize_response(ctx)
    assert ctx.writes == 1
    assert ctx["response"].result is ctx["result"]
    assert ctx["result"].key == "value"


@pytest.mark.asyncio
async def test_http_lazy_views_respect_replacement_and_deletion(ladder, monkeypatch):
    app = ladder.build_app()
    seen = []

    async def capture(ctx):
        assert "channel" in ctx and "request" in ctx
        assert "channel" not in ctx.bag
        assert "request" not in ctx.bag
        marker = object()
        ctx.channel = marker
        assert ctx.pop("channel") is marker
        assert "channel" not in ctx
        assert ctx.get("channel") is None
        request = ctx.setdefault("request", marker)
        assert request is not marker
        assert request is dict(ctx.items())["request"]
        seen.append(request.body)

    monkeypatch.setattr(app.tables["Probe"].hooks.create, "PRE_HANDLER", [capture])
    await ladder.exchange(app, "rpc")
    assert len(seen) == 1 and seen[0]


def test_compiled_resolution_follows_hook_reroute_and_new_plan():
    from tigrbl_atoms.atoms.dispatch.op_resolve import bind

    resolve = bind()
    dispatch = {"binding_protocol": "rpc", "binding_selector": "a"}
    ctx = SimpleNamespace(temp={"dispatch": dispatch, "route": {}})
    rows = [SimpleNamespace(alias=alias) for alias in ("one", "two")]
    ctx.kernel_plan = SimpleNamespace(
        opkey_to_meta={("rpc", "a"): 0, ("rpc", "b"): 1}, opmeta=rows
    )
    resolve(ctx)
    assert ctx.op == "one"
    dispatch["binding_selector"] = "b"
    resolve(ctx)
    assert ctx.op == "two"
    ctx.kernel_plan = SimpleNamespace(opkey_to_meta={("rpc", "b"): 0}, opmeta=rows)
    resolve(ctx)
    assert ctx.op == "one"


def test_projected_slots_do_not_share_mutable_containers():
    from tigrbl_runtime.executors.packed.hot_context import _PackedHotContextMixin

    hot = SimpleNamespace()
    values = ["a", 3]
    present = bytearray([1, 1])
    plan = SimpleNamespace(field_names=("a", "b"), assemble_order=(0, 1))
    hot.in_present_names = plan.field_names
    _PackedHotContextMixin._assemble_present_slots(hot, values, present, plan)
    hot.assembled_slot_values[0] = "changed"
    hot.assembled_slot_present[0] = 0
    assert values == hot.virtual_slot_values == ["a", 3]
    assert present == bytearray([1, 1])
    assert not any(hot.virtual_slot_present)
    hot.in_present_names = ("b",)
    _PackedHotContextMixin._assemble_present_slots(hot, values, bytearray([0, 1]), plan)
    assert hot.absent_fields == ("a",)
    assert hot.assembled_slot_present == bytearray([0, 1])


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["rpc", "ws_persistent", "wt_persistent"])
async def test_hook_installed_session_is_seen_by_next_phase(
    ladder, monkeypatch, carrier
):
    from tigrbl_atoms.atoms.sys.phase_db import PhaseDb

    hooks = (app := ladder.build_app()).tables["Probe"].hooks.create
    raw = object()
    seen = []

    async def install(ctx):
        assert ctx.get("_raw_db") is None and ctx.get("db") is None
        ctx._raw_db = raw

    async def check(ctx):
        seen.append(isinstance(ctx.db, PhaseDb) and ctx.db._db is raw)
        ctx._raw_db = None
        ctx.db = None

    monkeypatch.setattr(hooks, "PRE_HANDLER", [install])
    monkeypatch.setattr(hooks, "POST_HANDLER", [check])
    await ladder.exchange(app, carrier, count=1)
    assert seen == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "compiled, traced", [(True, False), (False, False), (True, True)]
)
async def test_carriers_enter_kernel_operation_once(
    ladder, monkeypatch, compiled, traced
):
    from tigrbl_kernel import operation_chain

    original = operation_chain.bind_operation
    entered = []
    phases = []
    traces = []

    def observe(*args):
        run = original(*args)

        async def counted(ctx, chains, invocation):
            entered.append(ctx)
            return await run(ctx, chains, invocation)

        return counted

    monkeypatch.setattr(operation_chain, "bind_operation", observe)
    app = ladder.build_app()
    app.runtime.compile_atom_runs = compiled
    if traced:

        def capture(kind, source, fields):
            if kind == "Atom":
                traces.append((fields["atom_phase"], fields["atom_label"]))

        app.trace_sink = app.runtime.trace_sink = capture
        app.trace_atoms = app.runtime.trace_atoms = True

    async def hook(ctx):
        phases.append(ctx.phase)

    hooks = app.tables["Probe"].hooks.create
    expected = ["PRE_HANDLER", "POST_HANDLER", "POST_COMMIT", "POST_RESPONSE"]
    for name in expected:
        monkeypatch.setattr(hooks, name, [*getattr(hooks, name), hook])

    reference = None
    for carrier in ("rpc", "ws_persistent", "wt_persistent"):
        count = 1 if carrier == "rpc" else 3
        phases.clear()
        traces.clear()
        before = len(entered)
        await ladder.exchange(app, carrier, count=count)
        assert len(entered) - before == count, carrier
        assert phases == expected * count
        if traced:
            body = [
                item
                for item in traces
                if item[0] in (*operation_chain.OPERATION_PHASES, "POST_COMMIT")
            ]
            if reference is None:
                reference = body
            assert reference and body == reference * count
    assert len({id(ctx) for ctx in entered}) == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("traced", [False, True])
async def test_decoded_rpc_reuses_selection_and_stream_value(
    ladder, monkeypatch, traced
):
    from tigrbl_atoms.atoms.dispatch import op_resolve

    lookups = []
    lookup = op_resolve._lookup_op_index

    def observe(*args):
        lookups.append(args[1:])
        return lookup(*args)

    class Sink:
        def __init__(self):
            self.batches = []

        def __call__(self, *args, **kwargs):
            pass

        def capture_atoms(self, transport, identity, anchor, records, formatter):
            self.batches.append([row[0] for row in records])

    sink = Sink()
    app = ladder.build_app()
    if traced:
        app.runtime.trace_atoms = app.trace_atoms = True
        app.runtime.trace_sink = app.trace_sink = sink
    monkeypatch.setattr(op_resolve, "_lookup_op_index", observe)
    outputs = []

    async def capture(ctx):
        outputs.append(ctx.temp)

    hooks = app.tables["Probe"].hooks.create
    monkeypatch.setattr(hooks, "POST_RESPONSE", [*hooks.POST_RESPONSE, capture])
    for carrier in ("rpc", "wt_persistent", "ws_persistent"):
        outputs.clear()
        sink.batches.clear()
        count = 1 if carrier == "rpc" else 3
        await ladder.exchange(app, carrier, count=count)
        assert len(outputs) == count
        assert not lookups
        if carrier == "wt_persistent":
            for temp in outputs:
                output = temp["egress"]
                assert "transport_response" not in output
                assert output["channel_payload"]["jsonrpc"] == "2.0"
        if traced:
            assert len(sink.batches) == count
            for labels in sink.batches:
                assert any(label.startswith("transport.receive") for label in labels)
                assert any(label.endswith("send") for label in labels)
                if carrier != "ws_persistent":
                    assert labels.count("dispatch.publish_selected") == 1
                    assert ("egress.http_response" in labels) == (carrier == "rpc")
                assert not any(
                    "sys:start_tx" in label or "response:template" in label
                    for label in labels
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_webtransport_notification_and_error_stay_on_channel(
    ladder, monkeypatch, fail
):
    import json

    app = ladder.build_app()
    calls = []

    async def hook(ctx):
        calls.append(ctx.phase)
        if fail:
            raise ValueError("hook failed")

    hooks = app.tables["Probe"].hooks.create
    monkeypatch.setattr(hooks, "PRE_HANDLER", [hook])
    scope = dict(
        type="webtransport",
        scheme="webtransport",
        path="/wt",
        headers=[],
        query_string=b"",
        http_version="3",
        ext={
            "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
            "webtransport": {"supports_bidi_streams": True},
        },
    )
    rpc = dict(jsonrpc="2.0", method=ladder.METHOD, params=ladder.DATA)
    events = iter(
        [
            dict(type="webtransport.connect", session_id="s"),
            *(
                dict(
                    type="webtransport.stream.receive",
                    session_id="s",
                    stream_id="4",
                    stream_direction="bidi",
                    data=ladder.encode_jsonrpc_record(frame),
                    more=i == 0,
                )
                for i, frame in enumerate([rpc, dict(rpc, id=42)])
            ),
            dict(type="webtransport.disconnect", session_id="s", code=0),
        ]
    )
    sent = []

    async def receive():
        return next(events)

    async def send(event):
        sent.append(event)

    await app(scope, receive, send)
    assert calls == ["PRE_HANDLER"] * 2
    assert [msg["type"] for msg in sent] == [
        "webtransport.accept",
        "webtransport.stream.send",
        "webtransport.close",
    ]
    reply = json.loads(sent[1]["data"][4:])
    assert reply["id"] == 42
    assert ("error" if fail else "result") in reply
