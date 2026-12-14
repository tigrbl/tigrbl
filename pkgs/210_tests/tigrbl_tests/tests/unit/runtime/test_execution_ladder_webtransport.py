"""Check the benchmark's lifecycle and response validation without timing thresholds."""

import json
from pathlib import Path

import pytest


@pytest.mark.asyncio
async def test_webtransport_ladder_reuses_stream_and_runs_hook_per_record(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_execution_ladder as ladder

    app = ladder.build_app()
    hooks = app.tables["Probe"].hooks.create
    invocations = []

    async def capture(ctx):
        invocations.append(ctx.temp["hot_ctx"])

    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, capture])
    sessions = []

    async def observe(scope, receive, send):
        events = []
        sessions.append(events)

        async def record():
            event = await receive()
            events.append(event)
            return event

        await app(scope, record, send)

    await ladder.exchange(observe, "wt")
    await ladder.exchange(observe, "wt_persistent", count=3)
    assert len(sessions) == 2
    for events, count in zip(sessions, (1, 3)):
        assert events[0]["type"] == "webtransport.connect"
        assert events[-1]["type"] == "webtransport.disconnect"
        records = events[1:-1]
        assert len(records) == count
        assert {event["stream_id"] for event in records} == {"4"}
        assert [event["more"] for event in records] == [True] * (count - 1) + [False]
        assert [json.loads(event["data"][4:])["id"] for event in records] == list(
            range(1, count + 1)
        )
    assert len(invocations) == len({id(hot) for hot in invocations}) == 4


@pytest.mark.asyncio
async def test_persistent_benchmark_rejects_duplicate_replies(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_execution_ladder as ladder

    async def duplicate(scope, receive, send):
        await send({"type": "webtransport.accept"})
        frame = ladder.encode_jsonrpc_record(
            {"jsonrpc": "2.0", "id": 1, "result": ladder.DATA}
        )
        for _ in range(2):
            await send(
                dict(
                    type="webtransport.stream.send",
                    stream_id="4",
                    session_id="s",
                    more=True,
                    data=frame,
                )
            )
        await send({"type": "webtransport.close"})

    with pytest.raises(AssertionError):
        await ladder.exchange(duplicate, "wt_persistent", count=2)


@pytest.mark.asyncio
async def test_session_binding_and_terminal_work_are_once_per_session(monkeypatch):
    from unittest.mock import Mock, patch

    from tigrbl_kernel import webtransport_selection
    from tigrbl_runtime.executors.packed import hot_context
    from tigrbl_runtime.executors.packed.executor import PackedPlanExecutor

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_execution_ladder as ladder

    app = ladder.build_app()
    app.trace_transport_events = True
    await ladder.exchange(app, "wt")
    previous = app._webtransport_trace_latest
    rows = Mock(wraps=webtransport_selection._webtransport_route_rows)
    monkeypatch.setattr(webtransport_selection, "_webtransport_route_rows", rows)
    project = Mock(wraps=hot_context.project_scope)
    monkeypatch.setattr(hot_context, "project_scope", project)
    invoke = PackedPlanExecutor.invoke
    channels = []

    async def observe(self, **kwargs):
        channel = kwargs["ctx"]["channel"]
        assert "probe" not in channel.headers
        channel.headers["probe"] = "set"
        channels.append(channel)
        return await invoke(self, **kwargs)

    with patch.object(PackedPlanExecutor, "invoke", observe):
        await ladder.exchange(app, "wt_persistent", count=8)
    # The warm plan reuses exact route metadata across isolated sessions.
    assert rows.call_count == 0
    assert project.call_count == 1
    assert len(channels) == len({id(channel) for channel in channels}) == 8
    assert len(app._webtransport_trace_snapshots) == 2
    assert app._webtransport_trace_snapshots[0] is previous
    for _ in range(16):
        await ladder.exchange(app, "wt")
    assert len(app._webtransport_trace_snapshots) == 16
    assert app._webtransport_trace_snapshots[-1] is app._webtransport_trace_latest


@pytest.mark.asyncio
async def test_decoded_stream_entry_keeps_request_and_validated_input(monkeypatch):
    from tigrbl_runtime.executors.packed import input_extract

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_execution_ladder as ladder

    app = ladder.build_app()
    hooks = app.tables["Probe"].hooks.create
    seen = []
    decoded = []
    original = input_extract.prepare_decoded_request

    def observe(services, ctx, hot):
        ready = original(services, ctx, hot)
        decoded.append(ready)
        return ready

    async def capture(ctx):
        envelope = json.loads(ctx.request.body)
        assert ctx.request.body == ctx.get("body")
        assert ctx.temp["dispatch"]["rpc_method"] == ladder.METHOD
        assert ctx.temp["route"]["rpc_envelope"]["id"] == envelope["id"]
        assert ctx.payload["name"] == envelope["params"]["name"]
        seen.append(envelope["id"])

    monkeypatch.setattr(input_extract, "prepare_decoded_request", observe)
    monkeypatch.setattr(hooks, "PRE_HANDLER", [*hooks.PRE_HANDLER, capture])
    await ladder.exchange(app, "wt_persistent", count=3)
    assert seen == [1, 2, 3]
    assert decoded == [True] * 3


@pytest.mark.asyncio
async def test_persistent_rpc_binds_writer_and_operation_once(monkeypatch):
    from unittest.mock import Mock, patch
    from tigrbl_atoms.atoms.framing import jsonrpc_records as framing
    from tigrbl_kernel.packed_access import BoundOperation
    from tigrbl_atoms.runtime_channel import WebTransportSessionState

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_execution_ladder as ladder

    writer = Mock(wraps=framing.bind_jsonrpc_writer)
    resolve = Mock(wraps=BoundOperation.resolve)
    monkeypatch.setattr(BoundOperation, "resolve", resolve)
    monkeypatch.setattr(framing, "bind_jsonrpc_writer", writer)
    app = ladder.build_app()
    with patch.object(
        WebTransportSessionState,
        "snapshot",
        side_effect=AssertionError("unused snapshot"),
    ):
        await ladder.exchange(app, "wt_persistent", count=8)
    # The benchmark constructs eight client requests via the standalone helper.
    assert writer.call_count == 9
    assert resolve.call_count == 1
    await ladder.exchange(app, "ws_persistent", count=8)
    # The same compiled operation is reused across carrier sessions.
    assert resolve.call_count == 1
    await ladder.exchange(app, "rpc")
    assert resolve.call_count == 1
    await ladder.exchange(ladder.build_app(), "ws_persistent", count=2)
    assert resolve.call_count == 2


def test_rpc_frame_composition():
    from tigrbl_core._spec.framing import (
        JsonRpcFramingSpec,
        LengthPrefixedFramingSpec,
        WholeMessageFramingSpec,
    )
    from tigrbl_atoms.atoms.framing.records import RecordPlan
    from tigrbl_atoms.atoms.framing import encode_jsonrpc_record

    payload = {"jsonrpc": "2.0", "method": "echo", "id": 2}
    spec = JsonRpcFramingSpec()
    assert isinstance(spec.record().framing, WholeMessageFramingSpec)
    plan = RecordPlan.link(spec.record(LengthPrefixedFramingSpec()))
    assert plan.encode(payload) == encode_jsonrpc_record(payload)
