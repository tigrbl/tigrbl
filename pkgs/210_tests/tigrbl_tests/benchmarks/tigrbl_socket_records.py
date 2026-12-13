"""Gated WebSocket operation lifetimes with native and incremental framing."""

import argparse
import asyncio
import json
from statistics import median
from time import perf_counter_ns

from tigrbl import OpSpec, TigrblApp, WsBindingSpec


def build(lifetime, counts, *, record=None, handler=None, hooks=(), deps=(), **options):
    async def echo(ctx):
        counts["operations"] += 1
        if handler:
            return await handler(ctx)
        if lifetime == "record":
            counts["records"] += 1
            return ctx.record
        stream = ctx.session.stream if lifetime == "session" else ctx.stream
        async for value in stream:
            counts["records"] += 1
            await stream.send(value)

    binding = WsBindingSpec(lifetime=lifetime, record=record, **options)
    return TigrblApp(
        ops=(
            OpSpec(
                alias="ws_echo",
                target="custom",
                persist="skip",
                expose_routes=False,
                expose_method=False,
                expose_rpc=False,
                exchange="bidirectional_stream",
                handler=echo,
                bindings=(binding,),
                hooks=hooks,
                deps=deps,
            ),
        )
    )


def scope(trace=False):
    return dict(
        type="websocket",
        scheme="ws",
        path="/ws",
        headers=[],
        query_string=b"",
        state={"tigrbl_websocket_trace_events": trace},
    )


async def exchange(app, counts, lifetime, values, trace=False):
    counts.update(operations=0, records=0, replies=0, sessions=0)
    gate = asyncio.Event()
    carrier = scope(trace)

    async def incoming():
        yield {"type": "websocket.connect"}
        for value in values:
            gate.clear()
            yield {
                "type": "websocket.receive",
                "text" if isinstance(value, str) else "bytes": value,
            }
            await gate.wait()
        yield {"type": "websocket.disconnect", "code": 1000}

    async def send(event):
        if event["type"] == "websocket.accept":
            counts["sessions"] += 1
        else:
            assert event["type"] == "websocket.send", event
            value = values[counts["replies"]]
            assert event["text" if isinstance(value, str) else "bytes"] == value
            counts["replies"] += 1
            gate.set()

    await asyncio.wait_for(app(carrier, incoming().__anext__, send), 3)
    assert counts == dict(
        operations=len(values) if lifetime == "record" else 1,
        records=len(values),
        replies=len(values),
        sessions=1,
    )
    if trace:
        assert len(carrier["state"]["tigrbl_websocket_trace"]) == len(values) * 2


async def measure(
    case,
    lifetime,
    items,
    blocks,
    *,
    record=None,
    trace=False,
    hook=False,
    separate=False,
    wt=False,
    exclusive=False,
):
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase
    from tigrbl_atoms.atoms.framing.records import RecordPlan
    from tigrbl_core import _spec as spec
    import tigrbl_owned_streams as transport

    hits = 0

    async def before(ctx):
        nonlocal hits
        hits += 1

    hooks = (HookSpec(phase=HookPhase.PRE_HANDLER, fn=before),) if hook else ()
    counts = {}
    values = [f"probe-{i:010}" for i in range(items)]
    if record is not None:
        plan = RecordPlan.link(record)
        if not isinstance(record.codec, spec.TextCodecSpec):
            values = [{"count": i} for i in range(items)]
        values = [plan.encode(value) for value in values]
    if wt:
        app, plan = transport.echo_app(
            lifetime, counts, record=record, hooks=hooks, exclusive_receive=exclusive
        )
    else:
        app = build(lifetime, counts, record=record, hooks=hooks)
    samples = []
    for _ in range(blocks + 1):
        hits = 0
        start = perf_counter_ns()
        if wt:
            await transport.exchange(app, plan, lifetime, counts, items, wires=values)
        elif separate:
            for value in values:
                await exchange(app, counts, lifetime, [value])
            # Each one-item exchange asserts its own operation, reply and session counts.
            counts.update(
                operations=items, records=items, replies=items, sessions=items
            )
        else:
            await exchange(app, counts, lifetime, values, trace)
        samples.append((perf_counter_ns() - start) / 1000 / items)
        assert hits == (counts["operations"] if hook else 0)
    print(
        json.dumps(
            dict(
                case=case,
                counts=counts,
                hooks=hits,
                us=median(samples[1:]),
                blocks=samples[1:],
            )
        ),
        flush=True,
    )


async def logical(items, blocks):
    """Example application envelopes carrying one record per logical stream."""
    counts = {}

    async def handler(ctx):
        async def echo(stream):
            counts["streams"] += 1
            async for value in stream:
                counts["records"] += 1
                await stream.send(value)

        await ctx.session.run_streams(
            echo, unpack=json.loads, pack=lambda *args: json.dumps(args)
        )

    app = build("session", counts, handler=handler, subprotocols=("example",))
    samples = []
    for _ in range(blocks + 1):
        counts.update(operations=0, streams=0, records=0, replies=0, sessions=0)
        gate = asyncio.Event()

        async def receive():
            yield {"type": "websocket.connect"}
            for i in range(items):
                gate.clear()
                yield {
                    "type": "websocket.receive",
                    "text": json.dumps([i, f"probe-{i:010}", True]),
                }
                await gate.wait()
            yield {"type": "websocket.disconnect"}

        async def send(event):
            if event["type"] == "websocket.accept":
                assert event["subprotocol"] == "example"
                counts["sessions"] += 1
                return
            key, value, final = json.loads(event["text"])
            if final:
                assert value is None and key == counts["replies"] - 1
                gate.set()
            else:
                assert key == counts["replies"] and value == f"probe-{key:010}"
                counts["replies"] += 1

        start = perf_counter_ns()
        await asyncio.wait_for(
            app(dict(scope(), subprotocols=["example"]), receive().__anext__, send), 5
        )
        samples.append((perf_counter_ns() - start) / 1000 / items)
        assert counts == dict(
            operations=1, streams=items, records=items, replies=items, sessions=1
        )
    print(
        json.dumps(
            dict(
                case="ws_logical",
                counts=counts,
                us=median(samples[1:]),
                blocks=samples[1:],
            )
        ),
        flush=True,
    )


async def main():
    from tigrbl_core import _spec as spec

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=160)
    parser.add_argument("--blocks", type=int, default=24)
    parser.add_argument("--binary", action="store_true")
    args = parser.parse_args()
    if min(args.items, args.blocks) < 1:
        parser.error("counts must be positive")
    size = (args.items, args.blocks)
    for lifetime in ("stream", "session", "record"):
        await measure("ws_" + lifetime, lifetime, *size)
        if lifetime == "record":
            await measure("ws_record_hook", lifetime, *size, hook=True)
        else:
            await measure("ws_" + lifetime + "_trace", lifetime, *size, trace=True)
    await measure("ws_new_connection", "stream", *size, separate=True)
    await logical(*size)
    text = spec.RecordSpec(spec.TextCodecSpec(), spec.LengthPrefixedFramingSpec())
    for lifetime in ("stream", "session", "record"):
        for wt in (False, True):
            name = ("wt_" if wt else "ws_") + lifetime + "_length"
            await measure(name, lifetime, *size, record=text, wt=wt)
    for lifetime in ("session", "stream"):
        await measure(
            "wt_" + lifetime + "_exclusive",
            lifetime,
            *size,
            record=text,
            wt=True,
            exclusive=True,
        )
    await measure("wt_record_hook", "record", *size, record=text, wt=True, hook=True)
    if args.binary:
        from tigrbl_stream_controls import binary_cases

        for codec, plan in binary_cases():
            for wt in (False, True):
                await measure(
                    ("wt_" if wt else "ws_") + codec,
                    "stream",
                    *size,
                    record=plan.spec,
                    wt=wt,
                )


if __name__ == "__main__":
    asyncio.run(main())
