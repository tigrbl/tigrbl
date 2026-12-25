import asyncio
from struct import pack

import pytest
from tigrbl import TigrblApp, ops


# Events and frame assertions determine completion. Leave room for coverage
# instrumentation and shared-runner pauses while still detecting deadlocks.
_DEADLOCK_TIMEOUT = 30


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["ws", "webtransport"])
@pytest.mark.parametrize("direction", ["upload", "download"])
@pytest.mark.parametrize("combined", [False, True])
@pytest.mark.parametrize("router", [False, True])
@pytest.mark.parametrize("managed", ["incremental", "buffered", None])
async def test_persistent_transfer(carrier, direction, combined, router, managed):
    from tigrbl import TigrblRouter
    from tigrbl_concrete._mapping.bound_ops import bound_operations

    seen = []

    async def upload(ctx):
        async for chunk in ctx.stream:
            seen.append(chunk)
        return {"size": sum(map(len, seen))}

    async def download(ctx):
        yield b"abc"
        yield b"def"

    path = "/file"
    if combined:
        carriers = ("http", "ws", "webtransport")
        declarations = (
            ops.upload(path="/upload", carriers=carriers, handler=upload),
            ops.download(path="/download", carriers=carriers, handler=download),
        )
        path = "/" + direction
    else:
        declarations = (
            getattr(ops, direction)(
                path=path,
                carriers=(carrier,),
                handler=upload if direction == "upload" else download,
            ),
        )
    if managed:
        from io import BytesIO
        from tigrbl import EngineSpec
        from tigrbl_core._spec import TransferSpec
        from tigrbl_engine_s3 import register

        class Client:
            def put_object(self, Key, Body, **kwargs):
                assert Key == "test"
                seen.extend((Body[:3], Body[3:]))

            def get_object(self, Key, **kwargs):
                assert Key == "test"
                return {"Body": BytesIO(b"abcdef")}

            def unexpected(self, **kwargs):
                raise AssertionError("unexpected multipart")

            create_multipart_upload = upload_part = complete_multipart_upload = (
                abort_multipart_upload
            ) = unexpected

        register()
        engine = EngineSpec(kind="s3", mapping={"client": Client(), "bucket": "test"})
        declarations = (
            getattr(ops, direction)(
                path=path + "/{key}",
                carriers=carriers if combined else (carrier,),
                engine=engine,
                transfer=TransferSpec(mode=managed),
            ),
        )
        path += "/{key}"
    if router:
        app = TigrblApp()
        app.include_router(TigrblRouter(ops=declarations))
    else:
        app = TigrblApp(ops=declarations)
    assert any(
        op.target == direction and binding.path == path and binding.proto == carrier
        for op, binding in bound_operations(app)
    )
    gate = asyncio.Event()
    sent = []
    scope = dict(
        type="websocket" if carrier == "ws" else carrier,
        path=path.replace("{key}", "test"),
        scheme=carrier,
        headers=[],
        query_string=b"",
        state={},
        http_version="3",
        subprotocols=["tigrbl.bytes.v1"],
    )
    chunks = [b"abc", b"def"] if direction == "upload" else []

    async def events():
        if carrier == "ws":
            yield dict(type="websocket.connect")
            for kind, body in [(0, b""), *((1, v) for v in chunks), (2, b"")]:
                yield dict(type="websocket.receive", bytes=pack("!IB", 1, kind) + body)
            await gate.wait()
            yield dict(type="websocket.disconnect", code=1000)
        else:
            yield dict(type="webtransport.connect", session_id="s")
            for chunk in [*chunks, b""]:
                yield dict(
                    type="webtransport.stream.receive",
                    session_id="s",
                    stream_id=4,
                    stream_direction="bidi",
                    data=chunk,
                    more=bool(chunk),
                )
            await gate.wait()
            yield dict(type="webtransport.disconnect", session_id="s", code=0)

    if carrier == "webtransport":
        scope["ext"] = {
            "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
            "webtransport": {"supports_bidi_streams": True},
        }

    async def send(message):
        if (
            managed
            and direction == "upload"
            and message["type"] in ("websocket.send", "webtransport.stream.send")
        ):
            if message.get("data") or message.get("bytes", b"")[4:5] == b"\x01":
                assert seen == chunks
        sent.append(message)
        if message["type"] == "websocket.send" and message["bytes"][4] in (2, 5):
            gate.set()
        if message["type"] == "webtransport.stream.send" and not message.get("more"):
            gate.set()

    watchdog = asyncio.timeout(_DEADLOCK_TIMEOUT)
    try:
        async with watchdog:
            await app(scope, events().__anext__, send)
    except TimeoutError:
        if not watchdog.expired():
            raise
        pytest.fail(
            f"{carrier} {direction} stalled after {_DEADLOCK_TIMEOUT}s: "
            f"terminal_frame={gate.is_set()}, chunks_seen={len(seen)}, "
            f"sent={[frame['type'] for frame in sent]}"
        )
    assert seen == chunks, sent
    data = (
        b"".join(
            m["bytes"][5:]
            for m in sent
            if m["type"] == "websocket.send" and m["bytes"][4] == 1
        )
        if carrier == "ws"
        else b"".join(
            m["data"] for m in sent if m["type"] == "webtransport.stream.send"
        )
    )
    assert data == (b'{"size": 6}' if direction == "upload" else b"abcdef"), sent


@pytest.mark.asyncio
async def test_slow_upload_does_not_block_other_ws_upload():
    release = asyncio.Event()
    finished = asyncio.Event()
    order = []

    async def upload(ctx):
        async for chunk in ctx.stream:
            if chunk == b"a":
                await release.wait()
            order.append(chunk)
        return {"stored": True}

    op = ops.upload(path="/files", handler=upload, carriers=("ws",))
    app = TigrblApp(ops=(op,))

    async def events():
        yield dict(type="websocket.connect")
        for key, data in ((1, b"a"), (2, b"b")):
            for kind, body in [(0, b""), (1, data), (2, b"")]:
                yield dict(
                    type="websocket.receive", bytes=pack("!IB", key, kind) + body
                )
        await finished.wait()
        yield dict(type="websocket.disconnect", code=1000)

    async def send(event):
        if event.get("bytes") == pack("!IB", 2, 2):
            release.set()
        if event.get("bytes") == pack("!IB", 1, 2):
            finished.set()

    await asyncio.wait_for(
        app(
            dict(
                type="websocket",
                scheme="ws",
                path="/files",
                headers=[],
                query_string=b"",
                state={},
                subprotocols=["tigrbl.bytes.v1"],
            ),
            events().__anext__,
            send,
        ),
        _DEADLOCK_TIMEOUT,
    )
    assert order == [b"b", b"a"]


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 2, 5, 16])
async def test_ws_credit_replenishment_is_bounded_and_progresses(capacity):
    from tigrbl_core._spec import TransferSpec

    grants = asyncio.Queue()
    complete = asyncio.Event()
    received = []

    async def upload(ctx):
        async for data in ctx.stream:
            received.append(data)
        return {"ok": True}

    op = ops.upload(
        path="/credit", handler=upload, carriers=("ws",),
        transfer=TransferSpec(chunk_size=64, max_buffer_bytes=64 * capacity),
    )
    app = TigrblApp(ops=(op,))

    async def events():
        yield dict(type="websocket.connect")
        yield dict(type="websocket.receive", bytes=pack("!IB", 1, 0))
        credit = await grants.get()
        assert credit == capacity
        for n in range(40):
            if not credit:
                credit = await grants.get()
                assert credit == max(1, capacity // 2)
            credit -= 1
            yield dict(type="websocket.receive", bytes=pack("!IBB", 1, 1, n))
        yield dict(type="websocket.receive", bytes=pack("!IB", 1, 2))
        await complete.wait()
        yield dict(type="websocket.disconnect", code=1000)

    async def send(event):
        data = event.get("bytes", b"")
        assert data != pack("!IB", 1, 5)
        if data.startswith(pack("!IB", 1, 4)):
            grants.put_nowait(data[5])
        elif data == pack("!IB", 1, 2):
            complete.set()

    scope = dict(type="websocket", scheme="ws", path="/credit", headers=[],
                 query_string=b"", state={}, subprotocols=["tigrbl.bytes.v1"])
    await asyncio.wait_for(app(scope, events().__anext__, send), _DEADLOCK_TIMEOUT)
    assert b"".join(received) == bytes(range(40))


@pytest.mark.asyncio
@pytest.mark.parametrize("negotiated", [True, False])
async def test_buffered_ws_download_borrows_only_negotiated_payloads(negotiated):
    from io import BytesIO
    from tigrbl import EngineSpec
    from tigrbl_core._spec import TransferSpec
    from tigrbl_engine_s3 import register

    content = b"a" * 4096 + b"b" * 4096

    class Client:
        def get_object(self, **kwargs):
            return {"Body": BytesIO(content)}

    register()
    engine = EngineSpec(kind="s3", mapping={"client": Client(), "bucket": "bench"})
    app = TigrblApp(ops=(ops.download(
        path="/obj/{key}", carriers=("ws",), engine=engine,
        transfer=TransferSpec(mode="buffered", chunk_size=4096, max_buffer_bytes=len(content)),
    ),))
    done = asyncio.Event()
    received = []

    async def events():
        yield dict(type="websocket.connect")
        for kind in (0, 2):
            yield dict(type="websocket.receive", bytes=pack("!IB", 1, kind))
        await done.wait()
        yield dict(type="websocket.disconnect", code=1000)

    async def send(event):
        data = event.get("bytes", b"")
        if isinstance(data, tuple):
            assert negotiated and data[0] == pack("!IB", 1, 1)
            assert isinstance(data[1], memoryview) and data[1].readonly
            received.append(bytes(data[1]))
        elif data.startswith(pack("!IB", 1, 1)):
            assert not negotiated
            received.append(data[5:])
        elif data == pack("!IB", 1, 2):
            done.set()

    scope = dict(type="websocket", scheme="ws", path="/obj/test", headers=[],
                 extensions={"tigr.websocket.segments": {}} if negotiated else {},
                 query_string=b"", state={}, subprotocols=["tigrbl.bytes.v1"])
    await asyncio.wait_for(app(scope, events().__anext__, send), _DEADLOCK_TIMEOUT)
    assert b"".join(received) == content
