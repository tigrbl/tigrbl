"""RPC compilation must preserve invocation boundaries across ASGI carriers."""

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest


@pytest.fixture
def ladder(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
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
