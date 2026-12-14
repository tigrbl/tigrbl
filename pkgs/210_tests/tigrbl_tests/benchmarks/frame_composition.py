"""Isolate serialization and framing from ASGI execution and handler costs.

Run beside tigrbl_execution_ladder.py --hooks. The two record boundaries model
whole messages and prefixed streams. Neither measurement includes carrier I/O.
"""

import argparse
import json
from statistics import median
from time import perf_counter_ns

from tigrbl_core._spec.framing import (
    AppFrameFramingSpec,
    JsonRpcFramingSpec,
    LengthPrefixedFramingSpec,
    RecordSpec,
    WholeMessageFramingSpec,
)
from tigrbl_core._spec.serialization import (
    BytesCodecSpec,
    CborCodecSpec,
    JsonCodecSpec,
    MessagePackCodecSpec,
)
from tigrbl_framing import RecordPlan, link_application_framing


def cases():
    value = {"name": "probe"}
    for label, boundary in (
        ("whole", WholeMessageFramingSpec()),
        ("prefixed", LengthPrefixedFramingSpec()),
    ):
        for codec, payload in (
            (BytesCodecSpec(), b"probe"),
            (JsonCodecSpec(), value),
            (MessagePackCodecSpec(), value),
            (CborCodecSpec(), value),
        ):
            yield f"{label}/{codec.kind}", RecordSpec(codec, boundary), payload
        yield (
            f"{label}/json/jsonrpc",
            JsonRpcFramingSpec().record(boundary),
            {
                "jsonrpc": "2.0",
                "method": "Probe.create",
                "params": value,
                "id": 1,
            },
        )


def measure(encode, decode, value, blocks, iterations):
    expected = decode(encode(value))
    assert expected == value
    timings = []
    for block in range(blocks + 1):
        start = perf_counter_ns()
        for _ in range(iterations):
            output = decode(encode(value))
        elapsed = perf_counter_ns() - start
        assert output == expected
        if block:
            timings.append(elapsed / iterations / 1000)
    return median(timings)


def run(blocks, iterations):
    if min(blocks, iterations) < 1:
        raise ValueError("counts must be positive")
    results = {}
    for name, spec, payload in cases():
        try:
            plan = RecordPlan.link(spec)
        except ValueError as exc:
            if not isinstance(exc.__cause__, ModuleNotFoundError):
                raise
            results[name] = {"skipped": str(exc)}
            continue
        reader = plan.reader()

        def read(data):
            (item,) = reader.feed(data)
            return item

        results[name] = measure(plan.bind_writer(), read, payload, blocks, iterations)
    binary = link_application_framing(AppFrameFramingSpec())
    results["binary"] = measure(
        binary.encode,
        binary.decode,
        {
            "version": 1,
            "kind": 1,
            "flags": 0,
            "length": 5,
            "payload": b"probe",
        },
        blocks,
        iterations,
    )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks", type=int, default=15)
    parser.add_argument("--iterations", type=int, default=1000)
    args = parser.parse_args()
    print(json.dumps({"median_us": run(args.blocks, args.iterations)}, indent=2))
