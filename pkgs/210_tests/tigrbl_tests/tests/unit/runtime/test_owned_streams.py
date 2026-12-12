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
        await incoming.put(dict(type="webtransport.disconnect", session_id="s"))
        await asyncio.wait_for(task, 2)
        assert "tigrbl.factories" not in scope["state"]
    finally:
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
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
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
async def test_bounded_inbox_overload_cleans_up(bench):
    async def blocked(ctx):
        await asyncio.Future()

    app, plan = bench.echo_app(
        "stream", dict(operations=0), queue_capacity=1, handler=blocked
    )
    scope = bench.scope()
    incoming = [
        dict(type="webtransport.connect", session_id="s"),
        bench.event(plan.encode("a") * 3),
    ]
    with pytest.raises(BufferError, match="queue"):
        await app(scope, AsyncMock(side_effect=incoming), AsyncMock())
    assert "tigrbl.factories" not in scope["state"]
