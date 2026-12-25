"""Nested invocation delivery diagnostics. Run separately from invocation_frames.py.

Use --collector with tigrcorn-asgi installed to exercise the actual HTTP collector.
Values are per-block wall times in microseconds/item, including instrumentation.
"""

import argparse
import asyncio
import json
from collections import Counter
from statistics import median
from time import perf_counter_ns as clock
from unittest.mock import patch

import invocation_frames as frames
from tigrbl_kernel import invocation_records


async def diagnose(row, mode, collector_type, blocks):
    label, app, carrier, groups, expected = row
    totals = Counter()
    dispatch = invocation_records.dispatch

    async def timed_dispatch(ctx, mount, name, deliver, **kwargs):
        async def write(reply):
            start = clock()
            try:
                await deliver(reply)
            finally:
                totals["writer"] += clock() - start

        await dispatch(ctx, mount, name, write, **kwargs)

    async def measured(scope, receive, send):
        collector = collector_type() if mode != "plain" else None

        async def callback(message):
            start = clock()
            if collector is None:
                await send(message)
            else:
                await collector(message)
            elapsed = clock() - start
            if carrier == "http" or message.get("data") or message.get("bytes"):
                totals["callback"] += elapsed

        if mode == "bound":
            callback.bind_tigr_correlation = collector.bind_tigr_correlation
        await app(scope, receive, callback)
        if collector is not None:
            collector.finalize()
            assert sum(k.lower() == b"x-correlation-id" for k, _ in collector.headers) == 1
            await send({"type": "http.response.body", "body": await collector.materialize_body()})

    samples = []
    with patch.object(invocation_records, "dispatch", timed_dispatch):
        for block in range(blocks + 1):
            totals.clear()
            responses = [
                await frames.exchange(measured, carrier, group, gate_times=totals)
                for group in groups
            ]
            assert [v for sent in responses for v in frames.bodies(sent)] == expected
            if block:
                assert totals["writer"] >= totals["callback"] > 0
                totals["framework_including_encode"] = totals["writer"] - totals["callback"]
                samples.append({k: v / 1000 / len(expected) for k, v in totals.items()})
    return {k: median(s[k] for s in samples) for k in samples[0]}


async def main(args):
    collector = None
    if args.collector:
        from tigrcorn_asgi.send import HTTPResponseCollector

        collector = HTTPResponseCollector
    results = {}
    for row in frames.cases(args.items):
        label, _, carrier, _, _ = row
        if "fresh" in label:
            continue
        modes = ("plain", "bound", "wrapped") if collector and carrier == "http" else ("plain",)
        for mode in modes:
            results[f"{label}/{mode}"] = await diagnose(row, mode, collector, args.blocks)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", action="store_true")
    parser.add_argument("--blocks", type=int, default=20)
    parser.add_argument("--items", type=int, default=100)
    asyncio.run(main(parser.parse_args()))
