"""Profile one warm loopback exchange separately from wall-clock samples."""

import asyncio
import json
import logging
import random
import socket
import sys
from pathlib import Path
from statistics import median
from struct import pack
from time import perf_counter_ns as clock

import httpx
import websockets
from tigrbl import Request as TQ
from tigrbl import Response as TR
from tigrbl import TigrblApp, ops
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer

logging.disable(logging.WARNING)
payload = random.Random(17).randbytes(1048576)
parts = [payload[i : i + 65536] for i in range(0, len(payload), 65536)]
media = "application/octet-stream"
import tempfile
from collections import Counter

import engine_transfers as et
from tigrcorn.constants import DEFAULT_QUIC_SECRET
from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.transports.quic.handshake import (
    QuicTlsHandshakeDriver,
    TransportParameters,
    generate_self_signed_certificate,
)

groups = ("client", "server", "application", "engine", "scheduler", "other")


def profile(frame, event, arg):
    if event != "call":
        return
    name = frame.f_globals.get("__name__", "")
    if name.startswith(
        (
            "tigrbl_engine",
            "tigrbl_base._base._engine_session",
            "engine_transfers.Client",
        )
    ):
        group = "engine"
    elif name.startswith("tigrcorn"):
        group = "server"
        if h3:
            parent = frame.f_back
            while parent:
                if (
                    parent.f_code.co_name in ("recv", "exchange")
                    and parent.f_globals is globals()
                ):
                    group = "client"
                    break
                parent = parent.f_back
    elif name.startswith(("httpx", "httpcore", "websockets", "h11")):
        group = "client"
    elif name.startswith(("asyncio", "_weakrefset")):
        group = "scheduler"
    elif name.startswith("tigrbl"):
        group = "application"
    else:
        group = "other"
    counts[group] += 1


counts = Counter()


async def bench(label, run, n=30):
    global h3
    h3 = label[2].startswith("H3")
    for _ in range(4):
        await run()
    samples = []
    for _ in range(n):
        t = clock()
        await run()
        samples.append((clock() - t) / 1000)
    counts.clear()
    sys.setprofile(profile)
    try:
        await run()
    finally:
        sys.setprofile(None)
    print(
        *label,
        round(median(samples), 1),
        sum(counts.values()),
        n,
        *(counts[g] for g in groups),
        sep=",",
        file=out,
        flush=True,
    )


def make(kind, mode):
    buf = mode == "buffered"
    if kind == "Tigrbl":

        async def upload(ctx):
            chunks = []
            n = 0
            async for chunk in ctx.stream:
                if buf:
                    chunks.append(chunk)
                n += len(chunk)
            if buf:
                assert b"".join(chunks) == payload
            assert n == len(payload)
            return {"ok": True}

        async def download(ctx):
            for chunk in parts:
                yield chunk

        carriers = ("ws", "webtransport") if buf else ("http", "ws", "webtransport")
        from tigrbl_core._spec import TransferSpec

        policy = TransferSpec(max_buffer_bytes=1048576)
        app = TigrblApp(
            ops=(
                ops.upload(
                    path="/upload", carriers=carriers, handler=upload, transfer=policy
                ),
                ops.download(
                    path="/download",
                    carriers=carriers,
                    handler=download,
                    transfer=policy,
                ),
            )
        )
        if buf:

            @app.post("/upload")
            async def buffer_in(request: TQ):
                assert request.body == payload
                return TR(content=b'{"ok":true}', media_type="application/json")

            @app.get("/download")
            async def buffer_out():
                return TR(content=payload, media_type=media)

        return app


async def live(server, kind, mode):
    app = make(kind, mode)
    if server == "Tigrcorn":
        srv = TigrCornServer(
            app,
            build_config(
                host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"], config={"http": {"etag_generation": "provided"}}
            ),
        )
        await srv.start()
        port = srv._listeners[0].server.sockets[0].getsockname()[1]
    try:
        addr = "127.0.0.1:" + str(port)
        async with httpx.AsyncClient(
            base_url="http://" + addr,
            trust_env=False,
            headers={"accept-encoding": "identity"},
        ) as client:
            for d in ("upload", "download"):

                async def req():
                    res = (
                        await client.post(
                            "/upload", content=payload, headers={"content-type": media}
                        )
                        if d == "upload"
                        else await client.get("/download")
                    )
                    assert res.status_code == 200 and (
                        res.json()["ok"] if d == "upload" else res.content == payload
                    ), (res.status_code, res.content[:80])

                await bench((server, kind, "H1.1", mode, d), req, 20)
        for d in ("upload", "download"):
            async with websockets.connect(
                "ws://" + addr + "/" + d,
                subprotocols=["tigrbl.bytes.v1"],
                proxy=None,
                compression=None,
                close_timeout=1,
            ) as ws:
                i = 0

                async def x():
                    nonlocal i
                    i += 1
                    head = pack("!I", i)
                    await ws.send(head + b"\x00")
                    if d == "upload":
                        for p in parts:
                            await ws.send(head + b"\x01" + p)
                    await ws.send(head + b"\x02")
                    received = []
                    while True:
                        m = await ws.recv()
                        if m[4] == 2:
                            break
                        if m[4] == 1:
                            received.append(m[5:])
                        assert m[4] != 5
                    assert (
                        json.loads(received[0])["ok"]
                        if d == "upload"
                        else b"".join(received) == payload
                    )

                await asyncio.wait_for(bench((server, kind, "WS", mode, d), x, 15), 12)
    finally:
        if server == "Tigrcorn":
            await srv.close()


async def h3test(app, kind, mode, size):
    cert, key = generate_self_signed_certificate("server.example")
    tmp = tempfile.TemporaryDirectory()
    cp = Path(tmp.name) / "cert.pem"
    kp = Path(tmp.name) / "key.pem"
    cp.write_bytes(cert)
    kp.write_bytes(key)
    srv = TigrCornServer(
        app,
        build_config(
            transport="udp",
            host="127.0.0.1",
            port=0,
            lifespan="off",
            http_versions=["3"],
            protocols=["http3"],
            ssl_certfile=str(cp),
            ssl_keyfile=str(kp),
        ),
    )
    await srv.start()
    port = srv._listeners[0].transport.get_extra_info("sockname")[1]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4194304)
    client = QuicConnection(
        is_client=True, secret=DEFAULT_QUIC_SECRET, local_cid=b"cli10001"
    )
    client.configure_handshake(
        QuicTlsHandshakeDriver(
            is_client=True,
            server_name="server.example",
            trusted_certificates=[cert],
            transport_parameters=TransportParameters(
                max_datagram_frame_size=65536, reset_stream_at=True
            ),
        )
    )
    core = HTTP3ConnectionCore(role="client")
    loop = asyncio.get_running_loop()
    peer = ("127.0.0.1", port)
    received = 0

    async def recv():
        nonlocal received
        data, _ = await loop.sock_recvfrom(sock, 65535)
        for e in client.receive_datagram(data):
            if e.kind == "stream":
                ack = client._build_ack_frame("application")
                received += 1
                if ack and (e.fin or received % every == 0):
                    sock.sendto(
                        client.send_frames([ack], packet_space="application"), peer
                    )
                st = core.receive_stream_data(e.stream_id, e.data, fin=e.fin)
                if st and st.ready:
                    return st

    try:
        sock.sendto(client.start_handshake(), peer)
        for _ in range(12):
            await asyncio.wait_for(recv(), 2)
            for dg in client.take_handshake_datagrams():
                sock.sendto(dg, peer)
            if client.handshake_driver.complete:
                break
        i = -4
        for d in ("download",):

            async def exchange():
                nonlocal i
                i += 4
                up = d == "upload"
                head = core.get_request(i).encode_request(
                    [
                        (b":method", b"GET"),
                        (b":path", b"/download"),
                        (b":scheme", b"https"),
                    ]
                )
                sock.sendto(client.send_stream_data(i, head, fin=True), peer)
                async with asyncio.timeout(1):
                    while True:
                        st = await recv()
                        if st:
                            assert (
                                json.loads(st.body)["ok"] if up else st.body == payload
                            ), str(st.body[:40])
                            return

            await bench(
                ("Tigrcorn", kind, "H3-lab-" + str(size), mode, d), exchange, 25
            )
    finally:
        sock.close()
        await srv.close()
        tmp.cleanup()


async def main():
    global payload, parts
    for mode in ("buffered", "incremental"):
        await live("Tigrcorn", "Tigrbl", mode)
    await et.main(observer=bench)
    payload = payload[:32768]
    parts = [payload[i : i + 1024] for i in range(0, len(payload), 1024)]
    await h3test(make("Tigrbl", "incremental"), "Tigrbl", "incremental", len(payload))


if __name__ == "__main__":
    every = 1
    with open(sys.argv[1], "w") as out:
        print(
            "server",
            "app",
            "carrier",
            "mode",
            "direction",
            "median_us",
            "calls",
            "samples",
            *groups,
            sep=",",
            file=out,
        )
        asyncio.run(main())
