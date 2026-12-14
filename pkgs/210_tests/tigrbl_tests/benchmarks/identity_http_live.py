"""Verified Tigrcorn HTTP connection lifetimes on loopback, including TLS."""

import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import ssl
import statistics
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import httpx
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer
from tigrcorn.constants import DEFAULT_QUIC_SECRET
from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.protocols.http3.codec import (
    FRAME_SETTINGS,
    STREAM_TYPE_CONTROL,
    encode_frame,
)
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.transports.quic.handshake import (
    generate_self_signed_certificate,
    QuicTlsHandshakeDriver,
    TransportParameters,
)
from tigrcorn.utils.bytes import encode_quic_varint

from identity_lifetimes import Probe
from tigrbl_execution_ladder import METHOD, DATA


def body(i):
    return json.dumps(dict(jsonrpc="2.0", method=METHOD, id=i, params=DATA)).encode()


def verify(raw, i):
    assert json.loads(raw) == dict(jsonrpc="2.0", id=i, result=DATA), raw


async def quic(port, cert, calls, sockets, concurrent):
    loop = asyncio.get_running_loop()
    target = ("127.0.0.1", port)
    times = []
    # Keep earlier UDP endpoints open until server shutdown to absorb late ACKs.
    sock = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    async with asyncio.timeout(15):
        sock.setblocking(False)
        start = perf_counter_ns()
        client = QuicConnection(
            is_client=True, secret=DEFAULT_QUIC_SECRET, local_cid=os.urandom(8)
        )
        client.configure_handshake(
            QuicTlsHandshakeDriver(
                is_client=True,
                server_name="server.example",
                trusted_certificates=[cert],
                transport_parameters=TransportParameters(),
            )
        )
        core = HTTP3ConnectionCore()

        async def read():
            data, _ = await asyncio.wait_for(loop.sock_recvfrom(sock, 65536), 3)
            states = {}
            for event in client.receive_datagram(data):
                if event.kind == "stream":
                    state = core.receive_stream_data(
                        event.stream_id, event.data, fin=event.fin
                    )
                    if state is not None:
                        states[event.stream_id] = state
            for raw in client.take_handshake_datagrams():
                sock.sendto(raw, target)
            return states

        sock.sendto(client.start_handshake(), target)
        while not client.handshake_driver.complete:
            await read()
        control = client.streams.next_stream_id(client=True, unidirectional=True)
        settings = encode_quic_varint(STREAM_TYPE_CONTROL) + encode_frame(
            FRAME_SETTINGS, b""
        )
        sock.sendto(client.send_stream_data(control, settings, fin=False), target)
        pending = {}
        correlations = set()
        for i in range(calls):
            payload = body(i)
            if i:
                start = perf_counter_ns()
            sid = i * 4
            headers = [
                (b":method", b"POST"),
                (b":scheme", b"https"),
                (b":authority", b"server.example"),
                (b":path", b"/rpc"),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ]
            request = core.get_request(sid).encode_request(headers, payload)
            sock.sendto(client.send_stream_data(sid, request, fin=True), target)
            pending[sid] = start
            if concurrent and 0 < i < calls - 1:
                continue
            while pending:
                for stream, response in (await read()).items():
                    if stream in pending and response.ended:
                        times.append((perf_counter_ns() - pending.pop(stream)) / 1000)
                        correlations.add(dict(response.headers)[b"x-correlation-id"])
                        verify(response.body, stream // 4)
        assert len(correlations) == calls
    return times


async def tcp(port, tls, version, calls, concurrent):
    times = []
    async with httpx.AsyncClient(
        http2=version == "2", verify=tls, trust_env=False
    ) as client:
        correlations = set()

        async def request(i):
            payload = body(i)
            start = perf_counter_ns()
            result = await client.post(
                f"https://127.0.0.1:{port}/rpc",
                content=payload,
                headers={
                    "host": "server.example",
                    "content-type": "application/json",
                    "accept-encoding": "identity",
                },
                extensions={"sni_hostname": "server.example"},
            )
            times.append((perf_counter_ns() - start) / 1000)
            assert result.http_version == "HTTP/" + version, result.http_version
            correlations.add(result.headers["x-correlation-id"])
            verify(result.content, i)
            return result.extensions["network_stream"]

        conn = await request(0)
        if concurrent:
            streams = await asyncio.gather(*(request(i) for i in range(1, calls)))
        else:
            streams = [await request(i) for i in range(1, calls)]
        assert all(item is conn for item in streams)
        assert len(correlations) == calls
    return times


async def measure(version, tracing, folder, cert, blocks=10, calls=9):
    probe = Probe(tracing)
    identities = []

    async def app(scope, receive, send):
        if scope["type"] == "http":
            identities.append(scope["extensions"]["tigr.transport_identity"])
        await probe.app(scope, receive, send)

    udp = version == "3"
    cfg = dict(transport="udp", protocols=["http3"]) if udp else {}
    config = build_config(
        host="127.0.0.1",
        port=0,
        lifespan="off",
        access_log=False,
        http_versions=[version],
        ssl_certfile=str(folder / "cert.pem"),
        ssl_keyfile=str(folder / "key.pem"),
        **cfg,
    )
    config.listeners[0].alpn_protocols = [
        "http/1.1" if version == "1.1" else "h" + version
    ]
    tls = ssl.create_default_context(cafile=str(folder / "cert.pem"))
    server = TigrCornServer(app, config)
    await server.start()
    sockets = ExitStack()
    samples = []
    try:
        listener = server._listeners[0]
        port = (
            listener.transport.get_extra_info("sockname")
            if udp
            else listener.server.sockets[0].getsockname()
        )[1]
        connections = set()
        for i in range(blocks + 2):
            identities.clear()
            before = probe.hits
            # Exercise multiplexing during warm-up, outside latency samples.
            concurrent = i == 1 and version != "1.1"
            times = await (
                quic(port, cert, calls, sockets, concurrent)
                if udp
                else tcp(port, tls, version, calls, concurrent)
            )
            assert probe.hits - before == len(identities) == calls
            first = identities[0]
            assert first["connection_id"] not in connections
            connections.add(first["connection_id"])
            assert all(x.connection is first.connection for x in identities)
            assert len({x["request_id"] for x in identities}) == calls
            if version != "1.1":
                assert len({x["http_stream_id"] for x in identities}) == calls
            if i >= 2:
                samples.append(times)
        assert bool(probe.events) == tracing
    finally:
        await server.close()
        sockets.close()
    return dict(
        first_us=statistics.median(row[0] for row in samples),
        reused_us=statistics.median(statistics.mean(row[1:]) for row in samples),
        samples=samples,
    )


async def main():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cert, key = generate_self_signed_certificate("server.example")
        (folder / "cert.pem").write_bytes(cert)
        (folder / "key.pem").write_bytes(key)
        for tracing in (False, True):
            for version in ("1.1", "2", "3"):
                result = await measure(version, tracing, folder, cert)
                print(
                    json.dumps(dict(version=version, tracing=tracing, **result)),
                    flush=True,
                )


if __name__ == "__main__":
    asyncio.run(main())
