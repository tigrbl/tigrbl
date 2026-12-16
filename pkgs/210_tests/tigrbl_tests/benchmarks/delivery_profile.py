"""Profile one warm loopback exchange separately from wall-clock samples."""

import argparse
import asyncio
import json
import logging
import random
import socket
import sys
import tempfile
from collections import Counter
from pathlib import Path
from statistics import median
from struct import pack
from time import perf_counter_ns as clock

import engine_transfers as et
import httpx
import websockets
from tigrbl import Request as TQ
from tigrbl import Response as TR
from tigrbl import TigrblApp, ops
from tigrcorn.config.load import build_config
from tigrcorn.constants import DEFAULT_QUIC_SECRET
from tigrcorn.protocols.http3 import HTTP3ConnectionCore
from tigrcorn.server.runner import TigrCornServer
from tigrcorn.transports.quic import QuicConnection
from tigrcorn.transports.quic.handshake import (
    QuicTlsHandshakeDriver,
    TransportParameters,
    generate_self_signed_certificate,
)

payload = random.Random(17).randbytes(1048576)

media = "application/octet-stream"
groups = ("client", "server", "application", "engine", "scheduler", "other")


def profile(frame, event, arg):
    if event != "call":
        return
    name = frame.f_globals.get("__name__", "")
    if name.startswith(
        (
            "tigrbl_engine",
            "tigrbl_base._base._engine_session",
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
    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        await run()
    finally:
        sys.setprofile(previous)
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


def make(mode):
    buf = mode == "buffered"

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

    policy = TransferSpec(chunk_size=chunk_size, max_buffer_bytes=1048576)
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
    app = make(mode)
    if server == "Tigrcorn":
        srv = TigrCornServer(
            app,
            build_config(
                host="127.0.0.1",
                port=0,
                lifespan="off",
                http_versions=["1.1"],
                config={"http": {"etag_generation": "provided"}}
                if options.provided
                else {},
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
                    if d == "download" and options.consume:
                        offset = 0
                        async with client.stream("GET", "/download") as res:
                            assert res.status_code == 200
                            async for block in res.aiter_raw():
                                assert block == reference[offset : offset + len(block)]
                                offset += len(block)
                        assert offset == len(reference)
                        return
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
                        # One MiB fits the initial window at both supported sizes.
                        grant = await ws.recv()
                        assert (
                            grant[:4] == head
                            and grant[4] == 4
                            and grant[5] >= len(parts)
                        )
                        for p in parts:
                            await ws.send(head + b"\x01" + p)
                    await ws.send(head + b"\x02")
                    received = []
                    offset = 0
                    while True:
                        m = await ws.recv()
                        if m[4] == 2:
                            break
                        if m[4] == 1:
                            if d == "download" and options.consume:
                                data = memoryview(m)[5:]
                                assert data == reference[offset : offset + len(data)]
                                offset += len(data)
                            else:
                                received.append(m[5:])
                        assert m[4] != 5
                    assert (
                        json.loads(received[0])["ok"]
                        if d == "upload"
                        else (
                            offset == len(payload)
                            if options.consume
                            else b"".join(received) == payload
                        )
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

    async def recv():
        while True:
            delay = (
                client.next_runtime_deadline()
                if client.handshake_driver.complete
                else None
            )
            try:
                async with asyncio.timeout(delay):
                    data, _ = await loop.sock_recvfrom(sock, 65535)
            except TimeoutError:
                for dg in client.take_pending_datagrams():
                    sock.sendto(dg, peer)
                continue
            break
        events = client.receive_datagram(data)
        if client.handshake_driver.complete:
            # Flush scheduled ACKs, MAX_DATA and MAX_STREAM_DATA exactly once.
            for dg in client.take_pending_datagrams():
                sock.sendto(dg, peer)
        for e in events:
            if e.kind == "stream":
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
                head = core.get_request(i).encode_request(
                    [
                        (b":method", b"GET"),
                        (b":path", b"/download"),
                        (b":scheme", b"https"),
                    ]
                )
                sock.sendto(client.send_stream_data(i, head, fin=True), peer)
                async with asyncio.timeout(8):
                    while True:
                        st = await recv()
                        if st:
                            assert st.body == payload, str(st.body[:40])
                            return

            await bench(
                ("Tigrcorn", kind, "H3-lab-" + str(size), mode, d), exchange, 25
            )
    finally:
        sock.close()
        await srv.close()
        tmp.cleanup()


async def wt_transfers(root):
    # Only the optional laboratory probe needs the companion repository fixtures.
    sys.path.insert(0, str(root.resolve()))
    from tests.support.webtransport_bidi import _start_wt_server, probe_wt_stream

    async def upload(ctx):
        size = 0
        received = []
        async for block in ctx.stream:
            size += len(block)
            if mode == "buffered":
                received.append(block)
        assert size == len(payload)
        if received:
            assert b"".join(received) == payload
        return {"ok": True}

    async def download(ctx):
        for block in parts:
            yield block

    for mode, direction in (
        ("incremental", "upload"),
        ("incremental", "download"),
        ("buffered", "upload"),
    ):
        up = direction == "upload"
        op = (ops.upload if up else ops.download)(
            path="/wt", carriers=("webtransport",), handler=upload if up else download
        )
        server, port, cert, tmp = await _start_wt_server(TigrblApp(ops=(op,)))
        times = []
        started = 0
        calls = 0
        previous = sys.getprofile()

        def count(frame, event, arg):
            nonlocal calls
            if event == "call":
                calls += 1

        def measure(start):
            nonlocal started
            if start:
                if len(times) == 8:
                    sys.setprofile(count)
                started = clock()
            else:
                if len(times) == 8:
                    sys.setprofile(previous)
                times.append((clock() - started) / 1000)

        try:
            async with asyncio.timeout(45):
                result = await probe_wt_stream(
                    "127.0.0.1",
                    port,
                    trusted_certificates=[cert],
                    child_payloads=((payload if up else b""),) * 9,
                    measure_child=measure,
                )
            assert len(result.stream_bodies) == len(times) == 9
            assert all(
                json.loads(v)["ok"] if up else v == payload
                for v in result.stream_bodies.values()
            )
            print(
                "Tigrcorn",
                "Tigrbl",
                "WT-lab-1048576",
                mode,
                direction,
                round(median(times[2:8]), 1),
                calls,
                6,
                *([""] * len(groups)),
                sep=",",
                file=out,
                flush=True,
            )
        finally:
            sys.setprofile(previous)
            await server.close()
            tmp.cleanup()


async def main():
    global payload, parts
    if options.wt_root:
        parts = [payload[i : i + 900] for i in range(0, len(payload), 900)]
        await wt_transfers(options.wt_root)
        return
    if not options.h3_only:
        for mode in ("buffered", "incremental"):
            await live("Tigrcorn", "Tigrbl", mode)
        await et.main(observer=bench)
    payload = payload[: options.h3_kib * 1024]
    parts = [payload[i : i + 1024] for i in range(0, len(payload), 1024)]
    await h3test(make("incremental"), "Tigrbl", "incremental", len(payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument(
        "--consume",
        action="store_true",
        help="Compare HTTP/WS chunks without joining them",
    )
    parser.add_argument(
        "--provided", action="store_true", help="Use provided-only HTTP/1.1 validators"
    )
    parser.add_argument("--chunk-kib", type=int, choices=[64, 256], default=64)
    parser.add_argument("--h3-only", action="store_true")
    parser.add_argument("--h3-kib", type=int, choices=[32, 1024], default=32)
    parser.add_argument(
        "--wt-root",
        type=Path,
        help="Run persistent WT using the Tigrcorn checkout at this path",
    )
    options = parser.parse_args()
    logging.disable(logging.WARNING)
    chunk_size = options.chunk_kib * 1024
    parts = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]
    reference = memoryview(payload)
    with open(options.csv, "w") as out:
        print(
            "server",
            "app",
            "carrier",
            "mode",
            "direction",
            "median_us",
            "calls",
            "samples",
            *(g + "_calls" for g in groups),
            sep=",",
            file=out,
        )
        asyncio.run(main())
