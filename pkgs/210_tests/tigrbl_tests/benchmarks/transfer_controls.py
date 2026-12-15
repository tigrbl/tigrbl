import asyncio
import json
import statistics
import sys
from itertools import islice

import invocation_frames as b


async def run():
    rows = list(islice(b.cases(80), 5))
    out = {}
    for case in rows:
        if "fresh" in case[0]:
            continue
        await b.measure(case)
        count = 0

        def profile(f, event, arg):
            nonlocal count
            if event == "call" and "tigrbl_" in f.f_code.co_filename:
                count += 1

        sys.setprofile(profile)
        try:
            await b.measure(case)
        finally:
            sys.setprofile(None)
        samples = [await b.measure(case) for i in range(11)]
        print(case[0], count, round(statistics.median(samples), 2))
        out[case[0]] = dict(
            calls=count, median=statistics.median(samples), samples=samples
        )
    from pathlib import Path

    Path(sys.argv[1]).write_text(json.dumps(out))


if __name__ == "__main__":
    asyncio.run(run())
