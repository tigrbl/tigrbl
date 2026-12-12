"""Gated, in-process WebTransport record, stream and session echo benchmark."""

import argparse
import asyncio
import json
from statistics import median
from time import perf_counter_ns

from tigrbl import (
    OpSpec,
    TigrblApp,
    WebTransportBindingSpec,
    WebSocketSession,
    WsBindingSpec,
)
from tigrbl_core._spec.framing import LengthPrefixedFramingSpec, RecordSpec
from tigrbl_core._spec.serialization import TextCodecSpec
from tigrbl_atoms.atoms.framing.records import RecordPlan


def echo_app(
    lifetime, counts, *, handler=None, hooks=(), profile="bidi_stream", **options
):
    async def echo(ctx):
        counts["operations"] += 1
        if handler:
            return await handler(ctx)
        if lifetime == "record":
            counts["records"] += 1
            return ctx.record

        async def drain(stream):
            async for value in stream:
                counts["records"] += 1
                await stream.send(value)
            await stream.finish()

        if lifetime == "stream":
            await drain(ctx.stream)
        else:
            async for stream in ctx.session:
                await drain(stream)

    record = options.pop(
        "record", RecordSpec(TextCodecSpec(), LengthPrefixedFramingSpec())
    )
    binding = WebTransportBindingSpec(
        profile=profile, lifetime=lifetime, record=record, **options
    )
    op = OpSpec(
        alias="echo",
        target="custom",
        persist="skip",
        expose_routes=False,
        expose_method=False,
        expose_rpc=False,
        exchange="bidirectional_stream",
        bindings=(binding,),
        handler=echo,
        hooks=hooks,
    )
    return TigrblApp(ops=(op,)), RecordPlan.link(record)


def scope():
    return dict(
        type="webtransport",
        scheme="webtransport",
        path="/wt",
        http_version="3",
        headers=[],
        query_string=b"",
        state={},
        ext={
            "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
            "webtransport": {"supports_bidi_streams": True},
        },
    )


def event(data, sid=4, more=True):
    return dict(
        type="webtransport.stream.receive",
        session_id="s",
        stream_id=sid,
        stream_direction="bidi",
        data=data,
        more=more,
    )


async def exchange(app, plan, lifetime, counts, n, *, separate=False, wires=None):
    counts.update(operations=0, records=0, sessions=0, streams=0, replies=0)
    sent = []
    if wires is None:
        values = [f"probe-{i:010}" for i in range(n)]
        wires = [plan.encode(value) for value in values]
    gate = asyncio.Event()
    streams = set()

    async def incoming():
        yield dict(type="webtransport.connect", session_id="s")
        for i, wire in enumerate(wires):
            sid = 4 * (i + 1) if separate else 4
            streams.add(sid)
            gate.clear()
            yield event(wire, sid, not separate)
            await gate.wait()
            assert sent[-1] == (sid, wire)
        if not separate:
            yield event(b"", more=False)
        yield dict(type="webtransport.disconnect", session_id="s", code=0)

    events = incoming()

    async def receive():
        return await events.__anext__()

    async def send(message):
        if message["type"] == "webtransport.accept":
            counts["sessions"] += 1
        elif message["type"] == "webtransport.stream.send" and message["data"]:
            assert message["session_id"] == "s"
            sent.append((message["stream_id"], message["data"]))
            gate.set()

    await asyncio.wait_for(app(scope(), receive, send), 5)
    counts.update(streams=len(streams), replies=len(sent))
    assert counts == dict(
        operations=n
        if lifetime == "record" or (separate and lifetime == "stream")
        else 1,
        sessions=1,
        streams=n if separate else 1,
        records=n,
        replies=n,
    ), counts


async def websocket(n, blocks, *, bound=False):
    counts = {}

    async def echo(ws):
        counts["operations"] += 1
        await ws.accept()
        if bound:
            stream = ws.stream
            for _ in range(n):
                data = await stream.receive()
                counts["records"] += 1
                await stream.send(data)
            await stream.finish()
            return
        for _ in range(n):
            data = await ws.receive_text()
            counts["records"] += 1
            await ws.send_text(data)
        await ws.close(code=1000)

    app = TigrblApp(
        ops=(
            OpSpec(
                alias="echo",
                target="custom",
                handler=WebSocketSession(echo),
                persist="skip",
                expose_routes=False,
                expose_rpc=False,
                expose_method=False,
                exchange="bidirectional_stream",
                bindings=(WsBindingSpec(proto="ws", lifetime="session"),),
            ),
        )
    )
    times = []
    for _ in range(blocks + 1):
        start = perf_counter_ns()
        counts.update(operations=0, records=0, sessions=0, replies=0)
        gate = asyncio.Event()
        values = [f"probe-{i:010}" for i in range(n)]

        async def incoming():
            yield dict(type="websocket.connect")
            for value in values:
                gate.clear()
                yield dict(type="websocket.receive", text=value)
                await gate.wait()
            yield dict(type="websocket.disconnect", code=1000)

        async def send(event):
            if event["type"] == "websocket.accept":
                counts["sessions"] += 1
            elif event["type"] == "websocket.send":
                assert event["text"] == values[counts["replies"]]
                counts["replies"] += 1
                gate.set()

        await asyncio.wait_for(
            app(
                dict(
                    type="websocket",
                    scheme="ws",
                    path="/ws",
                    headers=[],
                    query_string=b"",
                ),
                incoming().__anext__,
                send,
            ),
            5,
        )
        assert counts == dict(operations=1, records=n, sessions=1, replies=n)
        times.append((perf_counter_ns() - start) / 1000 / n)
    print(
        json.dumps(
            dict(
                case="websocket_bound" if bound else "websocket",
                counts=counts,
                us=median(times[1:]),
                blocks=times[1:],
            )
        )
    )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=160)
    parser.add_argument("--blocks", type=int, default=24)
    args = parser.parse_args()
    if min(args.items, args.blocks) < 1:
        parser.error("counts must be positive")
    await websocket(args.items, args.blocks)
    await websocket(args.items, args.blocks, bound=True)
    for lifetime, separate in (
        ("stream", False),
        ("session", False),
        ("record", False),
        ("stream", True),
    ):
        counts = {}
        app, plan = echo_app(lifetime, counts)
        times = []
        for _ in range(args.blocks + 1):
            start = perf_counter_ns()
            await exchange(app, plan, lifetime, counts, args.items, separate=separate)
            times.append((perf_counter_ns() - start) / 1000 / args.items)
        print(
            json.dumps(
                dict(
                    case=lifetime, counts=counts, us=median(times[1:]), blocks=times[1:]
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
