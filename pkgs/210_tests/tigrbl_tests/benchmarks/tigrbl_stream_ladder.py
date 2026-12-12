"""Benchmark raw ASGI streams, including setup, teardown and payload checks.

Run with --items 1 for session cost or --items 100 for sustained throughput.
HTTP yields one response chunk per item. One WebSocket session echoes each text
message. WebTransport dispatches one FIN-delimited text stream per item in a
shared session. The fragmented cases deliver all chunks on one stream and
invoke the handler once at FIN. Unidirectional streams are client uploads, bidi streams echo.
These are different operation counts and directions, not JSON-RPC latencies.
"""

import argparse
import asyncio
import json
from statistics import median
from time import perf_counter_ns

from tigrbl import (
    OpSpec,
    StreamingResponse,
    TigrblApp,
    WebSocketSession,
    WebTransportBindingSpec,
    WsBindingSpec,
)
from tigrbl_core._spec import TextFramingSpec

CASES = (
    "http_unidi",
    "ws_stream",
    "wt_unidi_fragmented",
    "wt_bidi_fragmented",
    "wt_unidi",
    "wt_bidi",
)


def build_stream_app(case, items):
    case = case.removesuffix("_fragmented")
    received = []

    async def socket(ws):
        await ws.accept()
        for _ in items:
            await ws.send_text(await ws.receive_text())
        await ws.close(code=1000)

    if case == "ws_stream":
        return TigrblApp(
            ops=(
                OpSpec(
                    alias="socket",
                    target="custom",
                    persist="skip",
                    expose_routes=False,
                    expose_method=False,
                    expose_rpc=False,
                    exchange="bidirectional_stream",
                    bindings=(
                        WsBindingSpec(
                            proto="ws", path="/ws", framing=TextFramingSpec()
                        ),
                    ),
                    handler=WebSocketSession(socket),
                ),
            )
        ), received

    app = TigrblApp()
    if case == "http_unidi":

        async def chunks():
            for item in items:
                yield item

        @app.get("/stream")
        async def stream():
            return StreamingResponse(chunks())

    elif case in ("wt_unidi", "wt_bidi"):
        bidi = case == "wt_bidi"

        async def handle(ctx):
            data = ctx.get("body")
            received.append((ctx.get("channel_message")["stream_id"], data))
            if bidi:
                return data.decode()

        app.add_route(
            "/wt",
            handle,
            methods=("POST",),
            tigrbl_binding=WebTransportBindingSpec(
                proto="webtransport",
                path="/wt",
                profile="bidi_stream" if bidi else "unidi_client_stream",
                inner_framing=TextFramingSpec(),
            ),
            tigrbl_exchange="bidirectional_stream" if bidi else "client_stream",
        )
    else:
        raise ValueError(case)
    return app, received


async def exchange(app, case, items, received):
    received.clear()
    fragmented = case.endswith("_fragmented")
    case = case.removesuffix("_fragmented")
    scope = dict(headers=[], query_string=b"")
    if case == "http_unidi":
        scope.update(
            type="http", path="/stream", method="GET", scheme="http", http_version="1.1"
        )
        events = [dict(type="http.request", body=b"", more_body=False)]
    elif case == "ws_stream":
        scope.update(type="websocket", path="/ws", scheme="ws")
        events = [
            dict(type="websocket.connect"),
            *(dict(type="websocket.receive", text=item.decode()) for item in items),
            dict(type="websocket.disconnect", code=1000),
        ]
    else:
        bidi = case == "wt_bidi"
        scope.update(
            type="webtransport",
            path="/wt",
            scheme="webtransport",
            http_version="3",
            ext={
                "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
                "webtransport": {
                    "supports_bidi_streams": True,
                    "supports_unidi_streams": True,
                },
            },
        )
        first = 4 if bidi else 2
        chunks = [
            (str(first if fragmented else first + 4 * i), item)
            for i, item in enumerate(items)
        ]
        streams = [(str(first), b"".join(items))] if fragmented else chunks
        events = [
            dict(type="webtransport.connect", session_id="s"),
            *(
                dict(
                    type="webtransport.stream.receive",
                    session_id="s",
                    stream_id=sid,
                    stream_direction="bidi" if bidi else "client_to_server",
                    data=item,
                    more=fragmented and i + 1 < len(chunks),
                )
                for i, (sid, item) in enumerate(chunks)
            ),
            dict(type="webtransport.disconnect", session_id="s", code=0),
        ]
    incoming = iter(events)
    sent = []

    async def receive():
        return next(incoming)

    async def send(event):
        sent.append(event)

    await app(scope, receive, send)
    if case == "http_unidi":
        assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 200
        assert all(event["type"] == "http.response.body" for event in sent[1:])
        assert all(event.get("more_body") for event in sent[1:-1])
        assert not sent[-1].get("more_body")
        assert [event["body"] for event in sent[1:] if event.get("body")] == items
    elif case == "ws_stream":
        assert sent[0]["type"] == "websocket.accept"
        assert sent[-1]["type"] == "websocket.close" and sent[-1]["code"] == 1000
        assert all(event["type"] == "websocket.send" for event in sent[1:-1])
        assert [event["text"].encode() for event in sent[1:-1]] == items
    else:
        assert received == streams
        assert (
            sent[-1]["type"] == "webtransport.close" and sent[-1]["session_id"] == "s"
        )
        if not bidi:
            # A receive-only operation suppresses the entire reply.
            assert [event["type"] for event in sent[:-1]] in (
                [],
                ["webtransport.accept"],
            )
            return
        assert sent[0]["type"] == "webtransport.accept"
        assert all(
            event["type"] == "webtransport.stream.send" and event["session_id"] == "s"
            for event in sent[1:-1]
        )
        assert [(event["stream_id"], event["data"]) for event in sent[1:-1]] == streams
        assert all(
            event["stream_direction"] == "bidi" and not event["more"]
            for event in sent[1:-1]
        )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=100)
    parser.add_argument("--blocks", type=int, default=12)
    parser.add_argument("--carrier", choices=CASES, action="append")
    args = parser.parse_args()
    if min(args.items, args.blocks) < 1:
        parser.error("counts must be positive")
    items = [f"probe-{i:010}".encode() for i in range(args.items)]
    for case in args.carrier or CASES:
        app, received = build_stream_app(case, items)
        await exchange(app, case, items, received)
        blocks = []
        for _ in range(args.blocks):
            start = perf_counter_ns()
            await exchange(app, case, items, received)
            blocks.append((perf_counter_ns() - start) / 1000 / args.items)
        print(
            json.dumps(
                dict(
                    case=case,
                    items=args.items,
                    bytes_per_item=len(items[0]),
                    operations=args.items if case in ("wt_unidi", "wt_bidi") else 1,
                    us_per_item=median(blocks),
                    blocks=blocks,
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
