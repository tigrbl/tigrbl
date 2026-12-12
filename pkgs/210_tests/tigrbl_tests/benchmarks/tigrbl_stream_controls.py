"""Additional warmed controls for tigrbl_owned_streams. Install optional codec providers for --binary."""

import asyncio
import argparse
import json
from statistics import median
from time import perf_counter_ns

from tigrbl import TigrblApp, OpSpec
from tigrbl_atoms.atoms.framing.records import RecordPlan
from tigrbl_core import _spec as spec


def binary_cases():
    from google.protobuf.descriptor_pb2 import FileDescriptorSet

    desc = FileDescriptorSet()
    file = desc.file.add(name="wire.proto", package="wire")
    file.message_type.add(name="Item").field.add(
        name="count", number=1, type=5, label=1
    )
    for codec in (
        spec.JsonCodecSpec(),
        spec.MessagePackCodecSpec(),
        spec.CborCodecSpec(),
        spec.ProtobufCodecSpec(
            descriptor_set=desc.SerializeToString(), message="wire.Item"
        ),
        spec.FixedLayoutCodecSpec(
            fields=(spec.FixedLayoutFieldSpec("count", "uint32"),)
        ),
    ):
        framing = (
            spec.FixedSizeFramingSpec(size=4)
            if codec.kind == "fixed"
            else spec.LengthPrefixedFramingSpec()
        )
        yield codec.kind, RecordPlan.link(spec.RecordSpec(codec, framing))


def binary(n, blocks):
    value = {"count": 42}
    for name, plan in binary_cases():
        wire = plan.encode(value)
        reader = plan.reader()
        expected = plan.codec.decode(wire[4:]) if name == "protobuf" else value
        if name == "protobuf":
            assert expected.count == 42
        writer = plan.new_framer()
        for mode in ("roundtrip", "fragmented", "coalesced"):
            times = []
            for _ in range(blocks + 1):
                start = perf_counter_ns()
                if mode == "roundtrip":
                    for _ in range(n):
                        body = writer.frame(plan.codec.encode(value))
                        assert reader.feed(body) == [expected]
                elif mode == "fragmented":
                    for _ in range(n):
                        assert reader.feed(wire[:1]) == []
                        assert reader.feed(wire[1:]) == [expected]
                else:
                    assert reader.feed(wire * n) == [expected] * n
                times.append((perf_counter_ns() - start) / 1000 / n)
            print(
                json.dumps(
                    dict(case=name, mode=mode, bytes=len(wire), us=median(times[1:]))
                )
            )


async def http(n, blocks):
    calls = 0

    async def ping(ctx):
        nonlocal calls
        calls += 1
        return {"name": "probe"}

    binding = spec.HttpRestBindingSpec(
        proto="http.rest", methods=("GET",), path="/probe", lifetime="request"
    )
    app = TigrblApp(
        ops=(
            OpSpec(
                alias="ping",
                target="custom",
                handler=ping,
                bindings=(binding,),
                persist="skip",
                expose_rpc=False,
                expose_method=False,
            ),
        )
    )

    async def receive():
        return dict(type="http.request", body=b"", more_body=False)

    times = []
    for _ in range(blocks + 1):
        start = perf_counter_ns()
        for _ in range(n):
            sent = []

            async def send(message):
                sent.append(message)

            await app(
                dict(
                    type="http",
                    path="/probe",
                    method="GET",
                    headers=[],
                    query_string=b"",
                    scheme="http",
                    http_version="1.1",
                ),
                receive,
                send,
            )
            assert sent[0]["status"] == 200 and json.loads(sent[-1]["body"]) == {
                "name": "probe"
            }, sent
        times.append((perf_counter_ns() - start) / 1000 / n)
    assert calls == n * (blocks + 1)
    operations = app.runtime.kernel.kernel_plan(app).packed.hot_op_plans
    assert any(op.alias == "ping" and op.direct_operation for op in operations)
    print(
        json.dumps(
            dict(
                case="http_direct",
                operations=calls,
                us=median(times[1:]),
                blocks=times[1:],
            )
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", action="store_true")
    parser.add_argument("--items", type=int, default=160)
    parser.add_argument("--blocks", type=int, default=24)
    args = parser.parse_args()
    if args.binary:
        binary(args.items, args.blocks)
    else:
        asyncio.run(http(args.items, args.blocks))
