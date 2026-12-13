import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tigrbl import (
    RecordSpec,
    TextCodecSpec,
    WholeMessageFramingSpec,
    LengthPrefixedFramingSpec,
    WsBindingSpec,
)


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import tigrbl_socket_records

    return tigrbl_socket_records


@pytest.mark.asyncio
@pytest.mark.parametrize("lifetime", ["stream", "record", "session"])
async def test_socket_echo(ws, lifetime):
    counts = {}
    record = RecordSpec(TextCodecSpec(), WholeMessageFramingSpec())
    app = ws.build(lifetime, counts, record=record)
    await ws.exchange(app, counts, lifetime, ["one", "", "three"], True)


@pytest.mark.parametrize("lifetime", ["session", "stream", "record"])
def test_socket_binding_roundtrip(lifetime):
    binding = WsBindingSpec(lifetime=lifetime)
    assert WsBindingSpec.from_dict(binding.to_dict()) == binding
    if lifetime != "session":
        assert isinstance(binding.record.framing, WholeMessageFramingSpec)


def test_socket_conflicts():
    from tigrbl_core._spec.framing import JsonRpcFramingSpec

    record = RecordSpec(TextCodecSpec(), WholeMessageFramingSpec())
    for opts in (
        dict(lifetime="request"),
        dict(lifetime="datagram"),
        dict(record=record, framing=JsonRpcFramingSpec()),
        dict(lifetime="stream", framing=JsonRpcFramingSpec()),
    ):
        with pytest.raises(ValueError):
            WsBindingSpec(**opts)
    assert WsBindingSpec(record=record).lifetime == "record"
    assert WsBindingSpec(lifetime="record", framing=JsonRpcFramingSpec()).record is None


async def drive(app, scope, *payloads):
    events = [
        {"type": "websocket.connect"},
        *[{"type": "websocket.receive", "bytes": v} for v in payloads],
        {"type": "websocket.disconnect", "code": 1000},
    ]
    output = AsyncMock()
    await app(scope, AsyncMock(side_effect=events), output)
    return [call.args[0] for call in output.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("lifetime", ["stream", "record", "session"])
async def test_socket_fragments_and_hook_lifetime(ws, lifetime):
    from tigrbl_atoms.atoms.framing.records import RecordPlan
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase

    spec = RecordSpec(TextCodecSpec(), LengthPrefixedFramingSpec())
    plan = RecordPlan.link(spec)
    seen = []

    async def before(ctx):
        seen.append(("before", ctx.get("record")))

    async def after(ctx):
        seen.append(("after", ctx.get("record")))

    counts = dict(operations=0, records=0)
    app = ws.build(
        lifetime,
        counts,
        record=spec,
        hooks=(
            HookSpec(phase=HookPhase.PRE_HANDLER, fn=before),
            HookSpec(phase=HookPhase.POST_HANDLER, fn=after),
        ),
    )
    first, second = plan.encode("first"), plan.encode("second")
    sent = await drive(app, ws.scope(), first[:2], first[2:] + second)
    assert sent == [
        {"type": "websocket.accept"},
        {"type": "websocket.send", "bytes": first},
        {"type": "websocket.send", "bytes": second},
    ]
    expected = ["first", "second"] if lifetime == "record" else [None]
    assert seen == [
        (phase, value) for value in expected for phase in ("before", "after")
    ]


@pytest.mark.asyncio
async def test_socket_negotiated_records(ws):
    from tigrbl_core._spec.protocols import (
        ApplicationProtocolSpec,
        SubprotocolSpec,
        NegotiationSpec,
    )
    from tigrbl_core._spec.serialization import BytesCodecSpec

    binary = RecordSpec(BytesCodecSpec(), WholeMessageFramingSpec())
    tokens = tuple(
        SubprotocolSpec(token, ApplicationProtocolSpec(token, "1", record=record))
        for token, record in (("Text", None), ("Bin", binary))
    )
    counts = dict(operations=0, records=0)
    app = ws.build(
        "session",
        counts,
        subprotocols=tokens,
        negotiation=NegotiationSpec(preference="client"),
    )
    sent = await drive(
        app, dict(ws.scope(), subprotocols=["Bin", "Text"]), bytes([255])
    )
    assert sent == [
        {"type": "websocket.accept", "subprotocol": "Bin"},
        {"type": "websocket.send", "bytes": bytes([255])},
    ]
    assert await drive(app, ws.scope()) == [{"type": "websocket.close", "code": 1002}]
    assert counts["operations"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "framing,data",
    [(WholeMessageFramingSpec(), b"large"), (LengthPrefixedFramingSpec(), b"xx")],
)
async def test_socket_record_limits_and_truncation(ws, framing, data):
    app = ws.build(
        "record",
        dict(operations=0, records=0),
        record=RecordSpec(TextCodecSpec(), framing, max_record_bytes=4),
    )
    with pytest.raises(ValueError):
        await drive(app, ws.scope(), data)


@pytest.mark.asyncio
async def test_socket_cancel_and_release(ws):
    started = asyncio.Event()
    streams = []

    async def consume(ctx):
        streams.append(ctx.stream)
        started.set()
        await ctx.stream.receive()

    app = ws.build("stream", dict(operations=0), handler=consume)
    queue = asyncio.Queue()
    queue.put_nowait({"type": "websocket.connect"})
    task = asyncio.create_task(app(ws.scope(), queue.get, AsyncMock()))
    try:
        await asyncio.wait_for(started.wait(), 2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    with pytest.raises(RuntimeError):
        await streams[0].send("late")


@pytest.mark.asyncio
async def test_socket_finish_once(ws):
    async def consume(ctx):
        await ctx.stream.finish()
        await ctx.stream.finish()

    app = ws.build("stream", dict(operations=0), handler=consume)
    assert await drive(app, ws.scope()) == [
        {"type": "websocket.accept"},
        {"type": "websocket.close", "code": 1000},
    ]


@pytest.mark.asyncio
async def test_logical_stream_extension(ws):
    import json

    async def session(ctx):
        async def echo(stream):
            async for value in stream:
                await stream.send(value)

        await ctx.session.run_streams(
            echo,
            unpack=json.loads,
            pack=lambda key, data, fin: json.dumps([key, data, fin]),
            max_streams=2,
            capacity=1,
        )

    app = ws.build(
        "session", dict(operations=0), handler=session, subprotocols=("example",)
    )
    incoming, outgoing = asyncio.Queue(), asyncio.Queue()
    task = asyncio.create_task(
        app(dict(ws.scope(), subprotocols=["example"]), incoming.get, outgoing.put)
    )
    try:
        await incoming.put({"type": "websocket.connect"})
        assert (await asyncio.wait_for(outgoing.get(), 2))["subprotocol"] == "example"
        for key, value, final in [(1, "a", False), (2, "b", True), (1, "c", True)]:
            await incoming.put(
                {"type": "websocket.receive", "text": json.dumps([key, value, final])}
            )
            response = await asyncio.wait_for(outgoing.get(), 2)
            assert json.loads(response["text"]) == [key, value, False]
            if final:
                response = await asyncio.wait_for(outgoing.get(), 2)
                assert json.loads(response["text"]) == [key, None, True]
        await incoming.put({"type": "websocket.disconnect"})
        await asyncio.wait_for(task, 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_logical_stream_limit_cancels_owners(ws):
    closed = asyncio.Event()

    async def session(ctx):
        async def block(stream):
            try:
                await asyncio.Future()
            finally:
                closed.set()

        await ctx.session.run_streams(
            block,
            unpack=lambda value: (value, "data", False),
            pack=lambda *args: "",
            max_streams=1,
        )

    app = ws.build("session", dict(operations=0), handler=session)
    with pytest.raises(RuntimeError, match="stream operation failed") as error:
        await drive(app, ws.scope(), b"one", b"two")
    assert isinstance(error.value.__context__, BufferError)
    assert str(error.value.__context__) == "logical stream limit"
    assert closed.is_set()


@pytest.mark.asyncio
async def test_socket_secure_template(ws):
    counts = dict(operations=0, records=0)
    app = ws.build("record", counts, proto="wss", path="/ws/{room}")
    sent = await drive(app, dict(ws.scope(), scheme="wss", path="/ws/blue"), b"hi")
    assert sent[-1] == {"type": "websocket.send", "text": "hi"}


@pytest.mark.asyncio
@pytest.mark.parametrize("deps", [False, True])
async def test_raw_record_compiler_keeps_hooks_and_dependencies(ws, deps, monkeypatch):
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase
    from tigrbl_kernel import _build

    seen = []
    runners = []
    original = _build._compose_raw_operation

    def capture(steps):
        result = original(steps)
        if result is not None:
            runners.append(result)
        return result

    monkeypatch.setattr(_build, "_compose_raw_operation", capture)

    async def dependency():
        seen.append("dependency")

    def before(ctx):
        seen.append((ctx.phase, ctx.record))

    async def after(ctx):
        seen.append((ctx.phase, ctx.result))

    async def handle(ctx):
        seen.append((ctx.phase, ctx.record))
        return ctx.record.upper()

    app = ws.build(
        "record",
        dict(operations=0),
        handler=handle,
        deps=(dependency,) if deps else (),
        hooks=(
            HookSpec(phase=HookPhase.PRE_HANDLER, fn=before),
            HookSpec(phase=HookPhase.POST_HANDLER, fn=after),
        ),
    )
    sent = await drive(app, ws.scope(), b"a", b"b")
    assert [msg["text"] for msg in sent[1:]] == ["A", "B"]
    expected = []
    for value in ["a", "b"]:
        if deps:
            expected.append("dependency")
        expected.extend(
            [
                ("PRE_HANDLER", value),
                ("HANDLER", value),
                ("POST_HANDLER", value.upper()),
            ]
        )
    assert seen == expected
    assert runners


@pytest.mark.asyncio
async def test_raising_hook_never_runs_handler_or_sends_result(ws):
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase

    async def fail(ctx):
        raise ValueError("broken pre-hook")

    counts = dict(operations=0)
    app = ws.build(
        "record", counts, hooks=(HookSpec(phase=HookPhase.PRE_HANDLER, fn=fail),)
    )
    sent = AsyncMock()
    with pytest.raises(RuntimeError, match="stream operation failed"):
        await app(
            ws.scope(),
            AsyncMock(
                side_effect=[
                    {"type": "websocket.connect"},
                    {"type": "websocket.receive", "text": "a"},
                ]
            ),
            sent,
        )
    assert counts["operations"] == 0
    assert [call.args[0]["type"] for call in sent.await_args_list] == [
        "websocket.accept",
        "websocket.close",
    ]
