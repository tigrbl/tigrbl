"""Exercise real byte handlers with a synthetic non-retaining ASGI peer."""

import asyncio
import gc
import json
import sys
import time
import tracemalloc
from pathlib import Path
from statistics import median
from struct import pack
from tigrbl import TigrblApp, ops

BLOCK = 65536


async def exchange(carrier, direction, count, app, stats):
    stats.update(received=0, first=None, count=count)
    scope = dict(
        type=carrier,
        scheme=carrier,
        path="/" + direction,
        headers=[],
        query_string=b"",
        state={},
        http_version="1.1",
    )
    gate = asyncio.Event()
    if carrier == "http":
        scope["method"] = "POST" if direction == "upload" else "GET"
    elif carrier == "websocket":
        scope.update(scheme="ws", subprotocols=["tigrbl.bytes.v1"])
    else:
        scope.update(
            http_version="3",
            ext={
                "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
                "webtransport": {"supports_bidi_streams": True},
            },
        )

    async def incoming():
        parts = count if direction == "upload" else 0
        if carrier == "http":
            for i in range(parts):
                yield dict(
                    type="http.request",
                    body=bytes([i % 256]) * BLOCK,
                    more_body=i + 1 < parts,
                )
            yield dict(type="http.request", body=b"", more_body=False)
        elif carrier == "websocket":
            yield dict(type="websocket.connect")
            yield dict(type="websocket.receive", bytes=pack("!IB", 1, 0))
            for i in range(parts):
                yield dict(
                    type="websocket.receive",
                    bytes=pack("!IB", 1, 1) + bytes([i % 256]) * BLOCK,
                )
                await asyncio.sleep(0)
            yield dict(type="websocket.receive", bytes=pack("!IB", 1, 2))
            await gate.wait()
            yield dict(type="websocket.disconnect", code=1000)
        else:
            yield dict(type="webtransport.connect", session_id="s")
            for i in range(parts + 1):
                yield dict(
                    type="webtransport.stream.receive",
                    session_id="s",
                    stream_id=4,
                    stream_direction="bidi",
                    data=bytes([i % 256]) * BLOCK if i < parts else b"",
                    more=i < parts,
                )
                await asyncio.sleep(0)
            await gate.wait()
            yield dict(type="webtransport.disconnect", session_id="s", code=0)

    async def send(msg):
        if msg["type"] == "websocket.send":
            kind = msg["bytes"][4]
            if kind == 5:
                gate.set()
                stats["error"] = True
            if kind == 2:
                gate.set()
            if kind != 1:
                return
            data = msg["bytes"][5:]
        elif msg["type"] == "webtransport.stream.send":
            if not msg["more"]:
                gate.set()
            data = msg["data"]
        elif msg["type"] == "http.response.body":
            data = msg["body"]
        else:
            return
        if direction == "download" and data:
            check(stats, data)

    stats["start"] = time.perf_counter_ns()
    await asyncio.wait_for(app(scope, incoming().__anext__, send), 5)
    elapsed = (time.perf_counter_ns() - stats["start"]) / 1000
    assert not stats.get("error") and stats["received"] == count, (
        carrier,
        direction,
        stats,
    )
    return elapsed, stats["first"]


def check(stats, chunk):
    if not stats["received"]:
        stats["first"] = (time.perf_counter_ns() - stats["start"]) / 1000
    assert len(chunk) == BLOCK and chunk == bytes([stats["received"] % 256]) * BLOCK
    stats["received"] += 1


async def run():
    stats = {}
    carriers = ("http", "ws", "webtransport")

    async def ingest(ctx):
        async for part in ctx.stream:
            check(stats, part)
        return {"ok": True}

    async def export(ctx):
        for i in range(stats["count"]):
            yield bytes([i % 256]) * BLOCK

    app = TigrblApp(
        ops=(
            ops.upload(path="/upload", carriers=carriers, handler=ingest),
            ops.download(path="/download", carriers=carriers, handler=export),
        )
    )
    rows = []
    for carrier in ("http", "websocket", "webtransport"):
        for direction in ("upload", "download"):
            for size in (1, 64):

                async def trial():
                    return await exchange(carrier, direction, size * 16, app, stats)

                await trial()
                samples = [await trial() for _ in range(7)]
                calls = 0

                def profile(frame, event, arg):
                    nonlocal calls
                    if event == "call" and "tigrbl_" in frame.f_code.co_filename:
                        calls += 1

                sys.setprofile(profile)
                try:
                    await trial()
                finally:
                    sys.setprofile(None)
                gc.collect()
                tracemalloc.start()
                try:
                    await trial()
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                row = dict(
                    carrier=carrier,
                    direction=direction,
                    MiB=size,
                    median_us=median(t[0] for t in samples),
                    first_us=median(t[1] for t in samples),
                    peak_python_bytes=peak,
                    calls=calls,
                )
                print(row, flush=True)
                rows.append(row)
    Path(sys.argv[1]).write_text(json.dumps(rows))


if __name__ == "__main__":
    asyncio.run(run())
