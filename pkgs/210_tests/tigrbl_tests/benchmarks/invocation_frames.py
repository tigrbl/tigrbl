"""Measure the same in-process ASGI echo through public invocation mounts."""

import argparse
import asyncio
import json
from functools import cache
from statistics import median, quantiles
from time import perf_counter_ns
from types import SimpleNamespace

from tigrbl import TigrblApp, OpSpec, WsBindingSpec, WebTransportBindingSpec
from tigrbl_core._spec import HttpRestBindingSpec, framing
from tigrbl_core._spec.serialization import (
    JsonCodecSpec,
    MessagePackCodecSpec,
    CborCodecSpec,
)
from tigrbl_framing import RecordPlan, register_application_framing
from tigrbl_owned_streams import scope, event


class Command(framing.ApplicationFramingSpec):
    pass


@cache
def command():
    caps = framing.ApplicationFrameCapabilities("command", supports_batch=True)
    invocation = framing.InvocationFraming(
        selector=lambda obj: obj.get("action") if isinstance(obj, dict) else None,
        payload=lambda obj: obj["input"],
        correlation=lambda obj: obj.get("tag"),
        expects_reply=lambda obj: "tag" in obj,
        batch=lambda obj: (
            obj["commands"]
            if isinstance(obj, dict) and isinstance(obj.get("commands"), list)
            else None
        ),
        result=lambda value, key: {"answer": value, "tag": key},
        error=lambda err, key: {"failed": err, "tag": key},
        failure=lambda reason, obj=None, **kw: {"failed": reason},
    )
    register_application_framing(
        Command,
        SimpleNamespace(
            CAPABILITIES=caps,
            link=lambda spec: framing.StructuredFraming(
                caps, lambda obj: obj, lambda obj: obj, invocation=invocation
            ),
        ),
    )
    return Command("command")


def operation(handler, whole, stream, name="echo"):
    return OpSpec(
        alias=name,
        target="custom",
        persist="skip",
        tx_scope="none",
        expose_routes=False,
        expose_method=False,
        expose_rpc=False,
        handler=handler,
        bindings=(
            HttpRestBindingSpec(
                proto="http.rest",
                path="/cmd",
                methods=("POST",),
                record=whole,
                invocation_selector=name,
            ),
            WsBindingSpec(path="/ws", record=whole, invocation_selector=name),
            WebTransportBindingSpec(
                path="/wt",
                profile="bidi_stream",
                record=stream,
                invocation_selector=name,
            ),
        ),
    )


async def exchange(app, carrier, wires, *, gate_replies=True, gate_times=None):
    sent = []
    if carrier == "http":
        # A request body reader need not resume after the final chunk.
        # An async generator here would schedule a finalizer per request.
        chunks = iter(enumerate(wires))

        async def receive():
            index, body = next(chunks)
            return dict(
                type="http.request", body=body, more_body=index + 1 < len(wires)
            )

        async def send_http(message):
            sent.append(message)

        await app(
            dict(
                type="http",
                scheme="http",
                method="POST",
                path="/cmd",
                headers=[],
                query_string=b"",
                http_version="1.1",
                state={},
            ),
            receive,
            send_http,
        )
        return sent

    gate = asyncio.Event()

    async def incoming():
        if carrier == "ws":
            yield dict(type="websocket.connect")
            for data in wires:
                yield dict(type="websocket.receive", bytes=data)
            yield dict(type="websocket.disconnect", code=1000)
        else:
            yield dict(type="webtransport.connect", session_id="s")
            for data in wires:
                gate.clear()
                yield event(data)
                if gate_replies:
                    await gate.wait()
            yield event(b"", more=False)
            yield dict(type="webtransport.disconnect", session_id="s", code=0)

    async def send(message):
        sent.append(message)
        if message.get("data"):
            if gate_times is None:
                gate.set()
            else:
                started = perf_counter_ns()
                gate.set()
                gate_times["gate"] += perf_counter_ns() - started

    if carrier == "wt":
        sc = scope()
    else:
        sc = dict(
            type="websocket",
            scheme=carrier,
            method="GET",
            path="/ws",
            headers=[],
            query_string=b"",
            http_version="1.1",
            state={},
        )
    await app(sc, incoming().__anext__, send)
    return sent


def bodies(sent):
    return [
        value
        for m in sent
        if (value := m.get("data") or m.get("bytes") or m.get("body"))
    ]


def cases(n):
    frame = command()

    async def echo(ctx):
        return ctx.payload

    for label, codec in (
        ("command-json", JsonCodecSpec()),
        ("command-msgpack", MessagePackCodecSpec()),
        ("command-cbor", CborCodecSpec()),
        ("jsonrpc-json", None),
    ):

        def spec(boundary):
            if codec is None:
                return framing.JsonRpcFramingSpec().record(boundary)
            return framing.RecordSpec(codec, boundary, application_frame=frame)

        whole = spec(framing.WholeMessageFramingSpec())
        stream = spec(framing.LengthPrefixedFramingSpec())
        app = TigrblApp(ops=(operation(echo, whole, stream),))
        for mode in ("http", "ws-fresh", "ws-persistent", "wt-fresh", "wt-persistent"):
            carrier = mode.split("-")[0]
            plan = RecordPlan.link(stream if carrier == "wt" else whole)
            requests = []
            expected = []
            for i in range(n):
                payload = {"n": i}
                if codec is None:
                    req = dict(jsonrpc="2.0", method="echo", params=payload, id=i)
                    reply = dict(jsonrpc="2.0", result=payload, id=i)
                else:
                    req = dict(action="echo", input=payload, tag=i)
                    reply = dict(answer=payload, tag=i)
                requests.append(plan.encode(req))
                expected.append(plan.encode(reply))
            groups = (
                [requests]
                if mode.endswith("persistent")
                else [[data] for data in requests]
            )
            yield label + "/" + mode, app, carrier, groups, expected


async def measure(case):
    label, app, carrier, groups, expected = case
    start = perf_counter_ns()
    responses = [await exchange(app, carrier, group) for group in groups]
    elapsed = perf_counter_ns() - start
    actual = [data for sent in responses for data in bodies(sent)]
    if actual != expected:
        raise AssertionError((label, actual[:1], expected[:1]))
    return elapsed / 1000 / len(expected)


async def run(items, blocks):
    matrix = list(cases(items))
    samples = {row[0]: [] for row in matrix}
    for row in matrix:
        await asyncio.wait_for(measure(row), 10)
    for i in range(blocks):
        for row in matrix:
            samples[row[0]].append(await asyncio.wait_for(measure(row), 10))
        matrix = matrix[7:] + matrix[:7]
    report = {}
    for key, values in samples.items():
        q1, _, q3 = quantiles(values, n=4, method="inclusive")
        report[key] = dict(p25=q1, median=median(values), p75=q3, us_per_item=values)
    print(json.dumps(dict(items=items, blocks=blocks, results=report), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=50)
    parser.add_argument("--blocks", type=int, default=12)
    args = parser.parse_args()
    if args.items < 1 or args.blocks < 2:
        parser.error("require at least one item and two blocks")
    asyncio.run(run(args.items, args.blocks))
