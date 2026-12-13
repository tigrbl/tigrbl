"""Loopback Tigrcorn JSON-RPC. Set TIGRCORN_SOURCE_ROOT and install httpx[http2] and aioquic."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import ssl
from statistics import median
import sys
import tempfile
from time import perf_counter_ns

import httpx
from aioquic.asyncio import QuicConnectionProtocol, connect
from aioquic.h3.connection import H3Connection
from aioquic.h3.events import DataReceived, HeadersReceived
from aioquic.quic.configuration import QuicConfiguration

import tigrbl_execution_ladder as ladder


class Client(QuicConnectionProtocol):
    """One sequential client. Each HTTP/3 request gets a new QUIC stream."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.http = H3Connection(self._quic)
        self.stream = None

    def quic_event_received(self, event):
        for item in self.http.handle_event(event):
            if (
                not isinstance(item, (HeadersReceived, DataReceived))
                or item.stream_id != self.stream
            ):
                continue
            if isinstance(item, HeadersReceived):
                self.status = dict(item.headers).get(b":status", self.status)
            else:
                self.body.extend(item.data)
            if item.stream_ended and not self.done.done():
                self.done.set_result(None)

    async def post(self, body):
        self.stream = self._quic.get_next_available_stream_id()
        self.done = asyncio.get_running_loop().create_future()
        self.status = None
        self.body = bytearray()
        self.http.send_headers(
            self.stream,
            [
                (b":method", b"POST"),
                (b":scheme", b"https"),
                (b":authority", b"server.example"),
                (b":path", b"/rpc"),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        )
        self.http.send_data(self.stream, body, end_stream=True)
        self.transmit()
        await asyncio.wait_for(self.done, 5)
        assert self.status == b"200", self.status
        return self.body


async def run(root, hooks, items):
    repo = Path(os.environ["TIGRCORN_SOURCE_ROOT"])
    for src in (repo / "src", *(repo / "pkgs").glob("*/src")):
        sys.path.insert(0, str(src))
    from tigrcorn.config.load import build_config
    from tigrcorn.server.runner import TigrCornServer
    from tigrcorn.transports.quic.handshake import generate_self_signed_certificate

    cert, key = generate_self_signed_certificate("server.example")
    crt, pem = root / "cert.pem", root / "key.pem"
    crt.write_bytes(cert)
    pem.write_bytes(key)
    tls = ssl.create_default_context(cafile=str(crt))
    tls.set_ecdh_curve("X25519")
    app = ladder.build_app()
    hits = 0

    async def hook(ctx):
        nonlocal hits
        hits += 1

    if hooks:
        app.tables["Probe"].hooks.create.PRE_HANDLER = [hook]

    # The client sends one request at a time on this event loop.
    boundaries = []

    async def instrument(scope, receive, send):
        entry = perf_counter_ns()

        async def emit(event):
            if event["type"] == "http.response.body" and not event.get("more_body"):
                boundaries.append((entry, perf_counter_ns()))
            await send(event)

        await app(scope, receive, emit)

    async def measure(case, post):
        before = hits
        times = []
        spans = []
        for i in range(items + 3):
            body = json.dumps(
                dict(jsonrpc="2.0", id=i, method=ladder.METHOD, params=ladder.DATA)
            ).encode()
            boundaries.clear()
            start = perf_counter_ns()
            reply = await post(body)
            end = perf_counter_ns()
            ((entry, body_sent),) = boundaries
            assert start <= entry <= body_sent <= end
            elapsed = (end - start) / 1e6
            assert json.loads(reply) == dict(jsonrpc="2.0", id=i, result=ladder.DATA), (
                reply
            )
            if i >= 3:
                times.append(elapsed)
                spans.append(
                    (
                        (entry - start) / 1e6,
                        (body_sent - entry) / 1e6,
                        (end - body_sent) / 1e6,
                    )
                )
        assert hits - before == (items + 3 if hooks else 0)
        print(
            json.dumps(
                dict(
                    case=case,
                    hooks=hooks,
                    ms=median(times),
                    samples=times,
                    boundaries_ms=dict(
                        zip(
                            ("client_to_asgi", "asgi_to_body", "body_to_client"),
                            map(median, zip(*spans)),
                            strict=True,
                        )
                    ),
                )
            ),
            flush=True,
        )

    for version in ["1.1", "2", "3"]:
        options = dict(transport="udp", protocols=["http3"]) if version == "3" else {}
        server = TigrCornServer(
            instrument,
            build_config(
                host="127.0.0.1",
                port=0,
                lifespan="off",
                http_versions=[version],
                ssl_certfile=str(crt),
                ssl_keyfile=str(pem),
                **options,
            ),
        )
        await server.start()
        try:
            listener = server._listeners[0]
            if version == "3":
                port = listener.transport.get_extra_info("sockname")[1]
                config = QuicConfiguration(
                    is_client=True,
                    alpn_protocols=["h3"],
                    server_name="server.example",
                    cafile=str(crt),
                )
                async with connect(
                    "127.0.0.1", port, configuration=config, create_protocol=Client
                ) as quic:
                    await measure("h3", quic.post)
                continue
            port = listener.server.sockets[0].getsockname()[1]
            for fresh in [True, False] if version == "1.1" else [False]:
                connections = []
                async with httpx.AsyncClient(
                    verify=tls,
                    http2=version == "2",
                    http1=version == "1.1",
                    trust_env=False,
                    limits=httpx.Limits(max_keepalive_connections=0 if fresh else 1),
                ) as client:

                    async def post(body):
                        response = await client.post(
                            f"https://127.0.0.1:{port}/rpc",
                            content=body,
                            headers={
                                "content-type": "application/json",
                                "host": "server.example",
                                "accept-encoding": "identity",
                            },
                            extensions={"sni_hostname": "server.example"},
                        )
                        assert response.http_version == "HTTP/" + version
                        response.raise_for_status()
                        connections.append(response.extensions["network_stream"])
                        assert (
                            len(connections) == 1
                            or (connections[-1] is connections[0]) != fresh
                        )
                        return response.content

                    await measure("fresh" if fresh else "h" + version, post)
        finally:
            await server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hooks", action="store_true")
    parser.add_argument("--items", type=int, default=32)
    args = parser.parse_args()
    if args.items < 1:
        parser.error("positive items required")
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(run(Path(directory), args.hooks, args.items))
