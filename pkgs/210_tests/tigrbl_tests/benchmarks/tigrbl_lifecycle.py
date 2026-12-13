"""Measure ASGI lifecycle boundaries. Run in separate processes with and without --hooks."""

import argparse
import asyncio
import json
from statistics import median
from time import perf_counter_ns as now

import tigrbl_execution_ladder as ladder
from tigrbl_owned_streams import echo_app, scope


async def empty_stream(app):
    events = iter(
        [
            dict(type="webtransport.connect", session_id="s"),
            dict(type="webtransport.disconnect", session_id="s", code=0),
        ]
    )
    sent = []

    async def receive():
        return next(events)

    async def send(event):
        sent.append(event["type"])

    await app(scope(), receive, send)
    assert sent == ["webtransport.accept", "webtransport.close"], sent


async def sample(app, carrier, count, separate=False):
    marks = {}
    replies = []

    async def observe(scope, receive, send):
        start = now()

        async def emit(event):
            stamp = now()
            if event["type"].endswith(".accept"):
                marks["accept"] = (stamp - start) / 1000
            if event["type"].endswith(".send"):
                replies.append(stamp)
            await send(event)

        await app(scope, receive, emit)
        end = now()
        marks["scope"] = (end - start) / 1000
        if replies:
            marks["first"] = (replies[0] - start) / 1000
            marks["termination"] = (end - replies[-1]) / 1000
            if len(replies) > 1:
                marks["subsequent"] = (
                    (replies[-1] - replies[0]) / 1000 / (len(replies) - 1)
                )

    if carrier == "wt_empty_stream":
        await empty_stream(observe)
    else:
        await ladder.exchange(observe, carrier, count=count, separate_streams=separate)
    if carrier != "rpc":
        assert len(replies) == count
        assert ("accept" in marks) == (count > 0 or carrier != "wt_persistent")
    return marks


async def run(hooks, blocks, items):
    app = ladder.build_app()
    empty, _ = echo_app("stream", dict(operations=0, records=0), exclusive_receive=True)
    hits = 0

    async def hook(ctx):
        nonlocal hits
        assert ctx.phase == "PRE_HANDLER"
        hits += 1

    if hooks:
        app.tables["Probe"].hooks.create.PRE_HANDLER = [hook]
    cases = [
        ("rpc", 1, False),
        ("ws_persistent", 1, False),
        ("wt_persistent", 1, False),
        ("ws_persistent", items, False),
        ("wt_persistent", items, False),
        ("wt_persistent", items, True),
    ]
    if not hooks:
        cases.extend(
            [
                (k, 0, False)
                for k in ("ws_persistent", "wt_persistent", "wt_empty_stream")
            ]
        )
    for carrier, count, separate in cases:
        rows = []
        for block in range(blocks + 2):
            hits = 0
            repeats = max(1, items // max(1, count))
            samples = [
                await sample(
                    empty if carrier == "wt_empty_stream" else app,
                    carrier,
                    count,
                    separate,
                )
                for _ in range(repeats)
            ]
            assert hits == (count * repeats if hooks else 0)
            if block >= 2:
                rows.append(
                    {k: sum(s[k] for s in samples) / repeats for k in samples[0]}
                )
        print(
            json.dumps(
                dict(
                    carrier=carrier,
                    count=count,
                    separate=separate,
                    hooks=hooks,
                    us={k: median(row[k] for row in rows) for k in rows[0]},
                    blocks=rows,
                )
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hooks", action="store_true")
    parser.add_argument("--blocks", type=int, default=24)
    parser.add_argument("--items", type=int, default=80)
    args = parser.parse_args()
    if args.blocks < 1 or args.items < 2:
        parser.error("use positive blocks and at least two items")
    asyncio.run(run(args.hooks, args.blocks, args.items))
