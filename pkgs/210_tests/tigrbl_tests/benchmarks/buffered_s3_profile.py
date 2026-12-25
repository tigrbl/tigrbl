"""Time buffered S3 GET boundaries with an in-process client double."""

import asyncio
from statistics import median
from time import perf_counter_ns

import engine_transfers
import tigrbl_engine_s3.session as session


async def observe(label, run, n):
    if label[-2:] != ("buffered", "GET"):
        await run()  # Seed the object through the matching upload operation.
        return

    original = session._sdk
    timings = []

    async def measured(call, *args, **kwargs):
        def worker(*a, **kw):
            nonlocal started, ended
            started = perf_counter_ns()
            value = call(*a, **kw)
            ended = perf_counter_ns()
            return value

        submitted = started = ended = perf_counter_ns()
        result = await original(worker, *args, **kwargs)
        timings.append((started - submitted, ended - started, perf_counter_ns() - ended))
        return result

    session._sdk = measured
    samples = []
    try:
        for i in range(320):
            timings.clear()
            start = perf_counter_ns()
            await run()
            elapsed = perf_counter_ns() - start
            assert len(timings) == 1
            if i >= 20:
                samples.append((elapsed, *timings[0], elapsed - sum(timings[0])))
    finally:
        session._sdk = original
    print("total_us,submit_to_worker_us,worker_us,resume_us,remainder_us")
    print(",".join(str(round(median(column) / 1000, 2)) for column in zip(*samples)))


if __name__ == "__main__":
    asyncio.run(engine_transfers.main(observer=observe))
