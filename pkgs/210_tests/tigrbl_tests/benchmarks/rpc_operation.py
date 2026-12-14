"""Measure the hooked operation from first atom through POST_COMMIT.

Use fresh contexts and real adapters. Exclude receive, preparation, encoding,
and send by placing clocks inside the first and last selected phases.
Exclude the invocation adapter's response normalization between phase groups.
"""

import asyncio
import json
import statistics
from time import perf_counter_ns
from unittest.mock import patch

from identity_lifetimes import Probe, exchange
from tigrbl_kernel import operation_chain


async def measure(blocks=15, count=100):
    original = operation_chain.bind_operation
    durations = []
    started = None

    def begin(ctx):
        nonlocal started
        assert started is None
        started = perf_counter_ns()

    def finish(ctx):
        nonlocal started
        elapsed = perf_counter_ns() - started
        started = None
        durations.append(elapsed)

    def timed(link, operation, transient, post, normalize):
        def normalize_outside_clock(ctx):
            nonlocal started
            before = perf_counter_ns()
            result = normalize(ctx)
            if started is not None:
                started += perf_counter_ns() - before
            return result

        def insert(entries, clock, first):
            rows = list(entries)
            idx = 0 if first else -1
            phase, caps, calls = rows[idx]
            step = ((clock, False),)
            rows[idx] = (
                phase,
                caps,
                step + tuple(calls) if first else tuple(calls) + step,
            )
            return tuple(rows)

        if not operation or not post:
            return original(link, operation, transient, post, normalize)
        return original(
            link,
            insert(operation, begin, True),
            insert(transient, begin, True) if transient else transient,
            insert(post, finish, False),
            normalize_outside_clock,
        )

    samples = {key: [] for key in ("rpc", "ws_persistent", "wt_persistent")}
    with patch.object(operation_chain, "bind_operation", timed):
        probe = Probe(False)
        probe.mode = "supplied"
        probe.connection = "conn"
        for i in range(blocks + 2):
            for carrier in samples if i % 2 else reversed(samples):
                durations.clear()
                hits = probe.hits
                if carrier == "rpc":
                    for _ in range(count):
                        await exchange(probe, carrier)
                else:
                    await exchange(probe, carrier, count=count)
                assert probe.hits - hits == len(durations) == count, (
                    carrier,
                    len(durations),
                )
                if i >= 2:
                    samples[carrier].append(sum(durations) / count / 1000)
    return {
        key: dict(median_us=statistics.median(values), blocks=values)
        for key, values in samples.items()
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(measure())))
