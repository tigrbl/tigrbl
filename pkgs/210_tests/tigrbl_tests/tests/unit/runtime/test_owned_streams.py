import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from tigrbl_core import _spec as spec


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_owned_streams

    return tigrbl_owned_streams


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lifetime,separate",
    [("stream", False), ("session", False), ("record", False), ("stream", True)],
)
async def test_gated_delivery_before_fin(bench, lifetime, separate):
    counts = {}
    app, plan = bench.echo_app(lifetime, counts)
    await bench.exchange(app, plan, lifetime, counts, 5, separate=separate)


def test_conflicting_declarations():
    record = spec.RecordSpec(spec.TextCodecSpec(), spec.LengthPrefixedFramingSpec())
    for kwargs in (
        dict(lifetime="stream"),
        dict(record=record, lifetime="request"),
        dict(record=record, queue_capacity=0),
        dict(record=record, inner_framing=spec.TextFramingSpec()),
    ):
        with pytest.raises(ValueError):
            spec.WebTransportBindingSpec(profile="bidi_stream", **kwargs)


@pytest.mark.asyncio
async def test_multiplex_and_cleanup(bench):
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    cleanup_allowed = asyncio.Event()
    sent = asyncio.Queue()
    incoming = asyncio.Queue()

    async def handler(ctx):
        stream = ctx.stream
        if stream.stream_id == 4:
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
                await cleanup_allowed.wait()
        async for value in stream:
            await stream.send(value)

    app, plan = bench.echo_app("stream", dict(operations=0), handler=handler)
    scope = bench.scope()
    task = asyncio.create_task(app(scope, incoming.get, sent.put))

    async def next_event():
        return await asyncio.wait_for(sent.get(), 2)

    try:
        await incoming.put(dict(type="webtransport.connect", session_id="s"))
        assert (await next_event())["type"] == "webtransport.accept"
        first = plan.encode("a")
        await incoming.put(bench.event(first, 4))
        await asyncio.wait_for(entered.wait(), 2)
        await incoming.put(bench.event(first[:1], 8))
        await incoming.put(bench.event(first[1:] + plan.encode("b"), 8))
        for value in ("a", "b"):
            event = await next_event()
            assert event["stream_id"] == 8 and event["data"] == plan.encode(value)
            assert event["more"]
        await incoming.put(
            dict(type="webtransport.stream.reset", session_id="s", stream_id=4, code=1)
        )
        await asyncio.wait_for(cancelled.wait(), 2)
        await incoming.put(bench.event(first, 8, False))
        assert (await next_event())["data"] == first
        assert (await next_event())["more"] is False
        cleanup_allowed.set()
        await incoming.put(dict(type="webtransport.disconnect", session_id="s"))
        await asyncio.wait_for(task, 2)
        assert "tigrbl.factories" not in scope["state"]
    finally:
        cleanup_allowed.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_truncated_record_releases_session(bench):
    app, plan = bench.echo_app("record", dict(operations=0))
    receive = AsyncMock(
        side_effect=[
            dict(type="webtransport.connect", session_id="s"),
            bench.event(plan.encode("abc")[:-1], more=False),
        ]
    )
    scope = bench.scope()
    with pytest.raises(ValueError):
        await app(scope, receive, AsyncMock())
    assert "tigrbl.factories" not in scope["state"]


@pytest.mark.asyncio
async def test_record_op_hook_per_record(bench):
    counts = {}
    app, plan = bench.echo_app("record", counts)
    seen = []

    async def hook(ctx):
        seen.append(ctx.record)

    model = next(model for model in app.tables.values() if hasattr(model.hooks, "echo"))
    model.hooks.echo.PRE_HANDLER = [hook]
    await bench.exchange(app, plan, "record", counts, 3)
    assert seen == [f"probe-{i:010}" for i in range(3)]


@pytest.mark.asyncio
async def test_declared_operation_hooks(bench):
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase

    seen = []

    async def before(ctx):
        seen.append(("before", ctx.record))

    async def after(ctx):
        seen.append(("after", ctx.record))

    counts = {}
    app, plan = bench.echo_app(
        "record",
        counts,
        hooks=(
            HookSpec(phase=HookPhase.PRE_HANDLER, fn=before),
            HookSpec(phase=HookPhase.POST_HANDLER, fn=after),
        ),
    )
    await bench.exchange(app, plan, "record", counts, 2)
    assert seen == [
        (name, f"probe-{i:010}") for i in range(2) for name in ("before", "after")
    ]


@pytest.mark.asyncio
async def test_unidirectional_fragmented_records(bench):
    values = []

    async def upload(ctx):
        async for item in ctx.stream:
            values.append(item)

    app, plan = bench.echo_app(
        "stream", dict(operations=0), handler=upload, profile="unidi_client_stream"
    )
    payload = plan.encode("alpha") + plan.encode("beta")
    events = [
        dict(type="webtransport.connect", session_id="s"),
        dict(bench.event(payload[:3], 2), stream_direction="client_to_server"),
        dict(bench.event(payload[3:], 2, False), stream_direction="client_to_server"),
        dict(type="webtransport.disconnect", session_id="s"),
    ]
    send = AsyncMock()
    await app(bench.scope(), AsyncMock(side_effect=events), send)
    assert values == ["alpha", "beta"]
    assert [call.args[0]["type"] for call in send.await_args_list] == [
        "webtransport.accept",
        "webtransport.close",
    ]


@pytest.mark.asyncio
async def test_cancel_releases_owned_stream(bench):
    started = asyncio.Event()
    released = asyncio.Event()

    async def handler(ctx):
        started.set()
        try:
            await asyncio.Future()
        finally:
            released.set()

    app, plan = bench.echo_app("stream", dict(operations=0), handler=handler)
    scope = bench.scope()
    incoming = asyncio.Queue()
    await incoming.put(dict(type="webtransport.connect", session_id="s"))
    await incoming.put(bench.event(plan.encode("x")))
    task = asyncio.create_task(app(scope, incoming.get, AsyncMock()))
    # Race startup against app exit so a handler error is never hidden by
    # the deadlock guard. Startup time under coverage is not a latency test.
    ready = asyncio.create_task(started.wait())
    try:
        async with asyncio.timeout(30):
            await asyncio.wait((ready, task), return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                await task
                pytest.fail("WebTransport app exited before cancellation")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    finally:
        ready.cancel()
        task.cancel()
        await asyncio.gather(ready, task, return_exceptions=True)
    assert released.is_set() and "tigrbl.factories" not in scope["state"]


def test_lifetime_roundtrip():
    from tigrbl import OperationLifetime

    binding = spec.WebTransportBindingSpec(
        profile="bidi_stream",
        lifetime=OperationLifetime.STREAM,
        record=spec.RecordSpec(spec.TextCodecSpec(), spec.LengthPrefixedFramingSpec()),
    )
    assert spec.WebTransportBindingSpec.from_dict(binding.to_dict()) == binding


@pytest.mark.asyncio
async def test_coalesced_record_slots_are_independent(bench):
    contexts = []

    async def capture(ctx):
        assert "touched" not in ctx.channel.headers
        ctx.channel.headers["touched"] = "x"
        contexts.append(ctx)
        return ctx.record

    app, plan = bench.echo_app("record", dict(operations=0), handler=capture)
    events = [
        dict(type="webtransport.connect", session_id="s"),
        bench.event(plan.encode("one") + plan.encode("two"), more=False),
        dict(type="webtransport.disconnect", session_id="s"),
    ]
    send = AsyncMock()
    await app(bench.scope(), AsyncMock(side_effect=events), send)
    assert [ctx.record for ctx in contexts] == ["one", "two"]
    assert len({ctx.temp["identity"]["invocation_id"] for ctx in contexts}) == 2
    assert [
        c.args[0]["data"] for c in send.await_args_list if c.args[0].get("data")
    ] == [plan.encode("one"), plan.encode("two")]


@pytest.mark.asyncio
async def test_compiled_http_and_ws_controls(bench):
    import tigrbl_stream_controls

    await bench.websocket(3, 1)
    await tigrbl_stream_controls.http(3, 1)


@pytest.mark.asyncio
async def test_max_concurrent_limits_and_releases_readers(bench):
    record = spec.RecordSpec(spec.TextCodecSpec(), spec.LengthPrefixedFramingSpec())
    factory = spec.StreamFactorySpec(
        stream=spec.ProtocolStreamSpec("commands", "bidirectional", record),
        creation="per_invocation",
        initiator="client",
        max_concurrent=1,
    )
    app, plan = bench.echo_app(
        "stream", dict(operations=0, records=0), stream_factory=factory, record=record
    )
    scope = bench.scope()
    incoming = [
        dict(type="webtransport.connect", session_id="s"),
        bench.event(plan.encode("a"), 4),
        bench.event(plan.encode("b"), 8),
    ]
    with pytest.raises(ValueError, match="limit"):
        await app(scope, AsyncMock(side_effect=incoming), AsyncMock())
    assert "tigrbl.factories" not in scope["state"]


@pytest.mark.asyncio
async def test_overloaded_stream_fin_does_not_close_sibling(bench):
    async def handler(ctx):
        if ctx.stream.stream_id == 4:
            await asyncio.Future()
        async for value in ctx.stream:
            await ctx.stream.send(value)

    app, plan = bench.echo_app(
        "stream", dict(operations=0), queue_capacity=1, handler=handler
    )
    incoming = asyncio.Queue()
    outgoing = asyncio.Queue()
    task = asyncio.create_task(app(bench.scope(), incoming.get, outgoing.put))
    try:
        await incoming.put(dict(type="webtransport.connect", session_id="s"))
        assert (await asyncio.wait_for(outgoing.get(), 2))["type"] == "webtransport.accept"
        await incoming.put(bench.event(plan.encode("a") * 3))
        fin = await asyncio.wait_for(outgoing.get(), 2)
        assert fin["stream_id"] == 4 and not fin["more"]
        await incoming.put(bench.event(plan.encode("a"), 4, False))
        await incoming.put(bench.event(plan.encode("b"), 8, False))
        reply = await asyncio.wait_for(outgoing.get(), 2)
        assert reply["stream_id"] == 8 and reply["data"] == plan.encode("b")
        await incoming.put(dict(type="webtransport.disconnect", session_id="s"))
        await asyncio.wait_for(task, 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_bounded_inbox_overload_cleans_up(bench):
    async def blocked(ctx):
        await asyncio.Future()

    app, plan = bench.echo_app(
        "session", dict(operations=0), queue_capacity=1, handler=blocked
    )
    scope = bench.scope()
    incoming = [
        dict(type="webtransport.connect", session_id="s"),
        bench.event(plan.encode("a") * 3),
    ]
    with pytest.raises(BufferError, match="queue"):
        await app(scope, AsyncMock(side_effect=incoming), AsyncMock())
    assert "tigrbl.factories" not in scope["state"]


@pytest.mark.asyncio
async def test_single_reader_handoff_preserves_fifo_on_cancel():
    from tigrbl_atoms.atoms.transport.record_stream import StreamInbox

    inbox = StreamInbox(2)
    waiting = asyncio.create_task(anext(inbox))
    await asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="concurrent"):
        await anext(inbox)
    inbox.offer(None)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    inbox.offer("tail")
    with pytest.raises(BufferError):
        inbox.offer("overflow")
    inbox.end()
    assert [value async for value in inbox] == [None, "tail"]
    with pytest.raises(RuntimeError):
        inbox.offer("late")
    inbox = StreamInbox(1)
    waiting = asyncio.create_task(anext(inbox))
    await asyncio.sleep(0)
    inbox.offer("drop")
    inbox.end(discard=True)
    with pytest.raises(StopAsyncIteration):
        await waiting


@pytest.mark.asyncio
@pytest.mark.parametrize("tracing", [False, True])
async def test_owned_hooks_and_trace_are_independent(bench, monkeypatch, tracing):
    from unittest.mock import Mock
    from tigrbl_atoms.atoms.transport.asgi import _asgi_webtransport as wt
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase

    discover = Mock(wraps=wt._iter_webtransport_hooks)
    select = Mock(wraps=wt.select_webtransport_hooks)
    monkeypatch.setattr(wt, "_iter_webtransport_hooks", discover)
    monkeypatch.setattr(wt, "select_webtransport_hooks", select)
    seen = []

    async def capture(ctx):
        event = ctx["webtransport"]["event"]
        seen.append((event["type"], event["data"], event["more"]))

    counts = {}
    app, plan = bench.echo_app("stream", counts)
    app.hooks = tuple(
        HookSpec(phase=phase, fn=capture, family=("stream",), subevents=(subevent,))
        for phase, subevent in (
            (HookPhase.PRE_HANDLER, "stream.chunk.received"),
            (HookPhase.POST_HANDLER, "stream.chunk.emit"),
        )
    )
    scope = bench.scope()
    state = scope["state"]["tigrbl_webtransport"] = {"trace_events": tracing}
    monkeypatch.setattr(bench, "scope", lambda: scope)
    await bench.exchange(app, plan, "stream", counts, 4)
    assert discover.call_count == 1
    assert (
        sum(
            call.kwargs["metadata"]["family"] == "stream"
            for call in select.call_args_list
        )
        == 2
    )
    chunks = [plan.encode(f"probe-{i:010}") for i in range(4)] + [b""]
    assert seen == [
        (f"webtransport.stream.{direction}", data, bool(data))
        for data in chunks
        for direction in ("receive", "send")
    ]
    assert len(state["hook_trace"]) == 10
    assert ("trace" in state) == tracing
    if tracing:
        assert [e["type"] for e in state["trace"] if e.get("stream_id") == 4] == [
            row[0] for row in seen
        ]
    lane = state["session"].streams["4"]
    assert lane.chunks_received == lane.chunks_sent == 5
    assert lane.closed and lane.receive_closed and lane.send_closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"more": 1},
        {"stream_initiator": "server"},
        {"session_id": "foreign"},
        {"stream_direction": "client_to_server"},
        {"data": "text"},
        {"datagram_id": 2},
        {"lane_id": 1},
        {"stream_ordinal": True},
        {"framing": "text"},
        {"stream_direction": None},
    ],
)
async def test_reject_invalid_owned_continuation(bench, change):
    app, plan = bench.echo_app("stream", dict(operations=0, records=0))
    first = bench.event(plan.encode("first"))
    scope = bench.scope()
    with pytest.raises(ValueError):
        await app(
            scope,
            AsyncMock(
                side_effect=[
                    dict(type="webtransport.connect", session_id="s"),
                    first,
                    dict(first, **change),
                ]
            ),
            AsyncMock(),
        )
    assert "tigrbl.factories" not in scope["state"]


@pytest.mark.asyncio
async def test_common_stream_capabilities(bench):
    from tigrbl import BoundStream
    from tigrbl_atoms.atoms.transport.bound_stream import HttpBodyStream
    from tigrbl_atoms.atoms.transport.websocket_unary import DirectWebSocketUnary

    send = AsyncMock()
    ws = DirectWebSocketUnary(
        receive=AsyncMock(
            side_effect=[
                dict(type="websocket.receive", text=""),
                dict(type="websocket.disconnect"),
            ]
        ),
        send=send,
        path="/ws",
        path_params={},
        buffered_message=dict(type="websocket.receive", bytes=b"first"),
    )
    assert isinstance(ws.stream, BoundStream) and ws.stream is ws.stream
    assert [v async for v in ws.stream] == [b"first", ""]
    with pytest.raises(RuntimeError):
        await ws.stream.send("late")
    await ws.stream.finish()
    send.assert_not_awaited()
    body = HttpBodyStream(send)
    assert isinstance(body, BoundStream)
    with pytest.raises(NotImplementedError):
        await body.receive()
    await body.send(b"chunk")
    await body.finish()
    await body.finish()
    assert [call.args[0]["more_body"] for call in send.await_args_list] == [True, False]
    with pytest.raises(RuntimeError):
        await body.send(b"late")

    async def consume(ctx):
        stream = ctx.stream
        assert isinstance(stream, BoundStream)
        assert "cancel" in stream.capabilities
        assert await stream.receive() == "first"
        await stream.cancel()
        with pytest.raises(StopAsyncIteration):
            await stream.receive()
        with pytest.raises(RuntimeError):
            await stream.send("late")
        with pytest.raises(NotImplementedError):
            await stream.reset()
        done.set()

    done = asyncio.Event()
    app, plan = bench.echo_app("stream", dict(operations=0), handler=consume)

    async def events():
        yield dict(type="webtransport.connect", session_id="s")
        yield bench.event(plan.encode("first"))
        await asyncio.wait_for(done.wait(), 2)
        yield dict(type="webtransport.disconnect", session_id="s")

    await app(bench.scope(), events().__anext__, AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("lifetime", ["session", "stream"])
@pytest.mark.parametrize("separate", [False, True])
async def test_exclusive_carrier(bench, lifetime, separate):
    counts = {}
    app, plan = bench.echo_app(lifetime, counts, exclusive_receive=True)
    await bench.exchange(app, plan, lifetime, counts, 5, separate=separate)


def test_exclusive_requires_long_lived_owner():
    record = spec.RecordSpec(spec.TextCodecSpec(), spec.LengthPrefixedFramingSpec())
    with pytest.raises(ValueError):
        spec.WebTransportBindingSpec(
            profile="bidi_stream", record=record, exclusive_receive=True
        )
    binding = spec.WebTransportBindingSpec(
        profile="bidi_stream", record=record, lifetime="stream", exclusive_receive=True
    )
    assert binding.stream_factory.max_concurrent == 1
    assert spec.WebTransportBindingSpec.from_dict(binding.to_dict()) == binding


@pytest.mark.asyncio
async def test_exclusive_receive_rejects_interleaved_streams(bench):
    app, plan = bench.echo_app(
        "stream", dict(operations=0, records=0), exclusive_receive=True
    )
    scope = bench.scope()
    with pytest.raises(RuntimeError, match="stream operation failed") as error:
        await app(
            scope,
            AsyncMock(
                side_effect=[
                    dict(type="webtransport.connect", session_id="s"),
                    bench.event(plan.encode("a")),
                    bench.event(plan.encode("b"), 8),
                ]
            ),
            AsyncMock(),
        )
    assert "exclusive" in str(error.value.__context__)
    assert "tigrbl.factories" not in scope["state"]


@pytest.mark.asyncio
async def test_exclusive_reads_inline_and_reset_releases_owner(bench):
    tasks = []

    async def consume(ctx):
        tasks.append(asyncio.current_task())
        async for item in ctx.stream:
            await ctx.stream.send(item)

    app, plan = bench.echo_app(
        "stream", dict(operations=0), handler=consume, exclusive_receive=True
    )

    async def events():
        yield dict(type="webtransport.connect", session_id="s")
        yield bench.event(plan.encode("a"))
        tasks.append(asyncio.current_task())
        yield dict(
            type="webtransport.stream.reset", session_id="s", stream_id=4, code=1
        )
        yield bench.event(plan.encode("b"), 8, False)
        yield dict(type="webtransport.disconnect", session_id="s")

    sent = AsyncMock()
    await app(bench.scope(), events().__anext__, sent)
    assert len(tasks) == 3 and len(set(tasks)) == 1
    assert [
        c.args[0]["stream_id"] for c in sent.await_args_list if c.args[0].get("data")
    ] == [4, 8]


@pytest.mark.asyncio
async def test_fragment_does_not_start_record_worker_until_complete(bench, monkeypatch):
    app, plan = bench.echo_app("record", dict(operations=0, records=0))
    wire = plan.encode("value")
    start = asyncio.create_task
    workers = []

    def capture(coro, **kwargs):
        if coro.__name__ == "run_stream":
            workers.append(coro)
        return start(coro, **kwargs)

    monkeypatch.setattr(asyncio, "create_task", capture)

    async def incoming():
        yield dict(type="webtransport.connect", session_id="s")
        yield bench.event(wire[:1])
        assert not workers
        yield bench.event(wire[1:])
        assert len(workers) == 1
        yield bench.event(b"", more=False)
        yield dict(type="webtransport.disconnect", session_id="s")

    send = AsyncMock()
    await app(bench.scope(), incoming().__anext__, send)
    assert [
        call.args[0]["data"]
        for call in send.await_args_list
        if call.args[0].get("data")
    ] == [wire]


@pytest.mark.asyncio
async def test_bound_encoder_obeys_live_credit_and_pause(bench):
    checked = []

    async def handler(ctx):
        stream = ctx.stream
        await stream.receive()
        stream.flow.credit = 1
        stream.flow.paused = True
        with pytest.raises(BlockingIOError):
            await stream.send("paused")
        stream.flow.paused = False
        before = stream.lane.chunks_sent
        await stream.send("allowed")
        assert stream.lane.chunks_sent == before + 1
        with pytest.raises(BlockingIOError):
            await stream.send("exhausted")
        assert stream.lane.chunks_sent == before + 1
        checked.append(stream.flow.credit)

    app, plan = bench.echo_app("stream", dict(operations=0), handler=handler)
    events = [
        dict(type="webtransport.connect", session_id="s"),
        bench.event(plan.encode("x"), more=False),
        dict(type="webtransport.disconnect", session_id="s"),
    ]
    send = AsyncMock()
    await app(bench.scope(), AsyncMock(side_effect=events), send)
    assert checked == [0]
    assert [
        call.args[0]["data"]
        for call in send.await_args_list
        if call.args[0].get("data")
    ] == [plan.encode("allowed")]


@pytest.mark.asyncio
async def test_compiled_stream_pipeline_reassembles_text_and_drains_zip(bench):
    from io import BytesIO
    from zipfile import ZipFile

    record = spec.RecordSpec(spec.BytesCodecSpec(), spec.LengthPrefixedFramingSpec())
    pipeline = spec.StreamPipelineSpec(spec.TextCodecSpec(), spec.ContainerSpec("zip"))
    factory = spec.StreamFactorySpec(
        spec.ProtocolStreamSpec("work", "bidirectional", record, pipeline=pipeline),
        "client",
        "on_demand",
    )
    seen = []

    async def echo(ctx):
        async for value in ctx.stream:
            seen.append(value)
            await ctx.stream.send(value.upper())

    app, plan = bench.echo_app(
        "stream", dict(operations=0), handler=echo, record=record, stream_factory=factory
    )
    archive = BytesIO()
    with ZipFile(archive, "w") as zipfile:
        zipfile.writestr("0", b"caf\xc3")
        zipfile.writestr("1", b"\xa9")
    wire = plan.encode(archive.getvalue())
    sent = asyncio.Queue()
    incoming = asyncio.Queue()
    scope = bench.scope()
    task = asyncio.create_task(app(scope, incoming.get, sent.put))
    try:
        await incoming.put(dict(type="webtransport.connect", session_id="s"))
        await incoming.put(bench.event(wire[:3]))
        await incoming.put(bench.event(wire[3:], more=False))
        assert (await asyncio.wait_for(sent.get(), 2))["type"] == "webtransport.accept"
        final = await asyncio.wait_for(sent.get(), 2)
        assert final["more"] is False
        assert seen == ["caf", "\xe9"]
        (output,) = plan.reader().feed(final["data"], final=True)
        with ZipFile(BytesIO(output)) as response:
            assert response.read("0") + response.read("1") == "CAF\xc9".encode()
        await incoming.put(dict(type="webtransport.disconnect", session_id="s"))
        await asyncio.wait_for(task, 2)
        assert "tigrbl.factories" not in scope["state"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
