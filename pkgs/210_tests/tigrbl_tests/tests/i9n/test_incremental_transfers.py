import pytest
from tigrbl import Response, TigrblApp
from tigrbl_core._spec import TransferSpec


@pytest.mark.asyncio
async def test_upload_executes_before_eof():
    seen = []
    app = TigrblApp()

    async def upload(ctx):
        async for chunk in ctx.stream:
            seen.append(chunk)
        return Response(content=b"ok", media_type="application/octet-stream")

    app.upload("/upload")(upload)
    events = iter((b"first", b"last"))
    sent = []

    async def receive():
        data = next(events)
        if data == b"last":
            assert seen == [b"first"]
        return dict(type="http.request", body=data, more_body=data == b"first")

    async def send(message):
        sent.append(message)

    await app(
        dict(
            type="http",
            method="POST",
            scheme="http",
            path="/upload",
            headers=[],
            query_string=b"",
            state={},
            http_version="1.1",
        ),
        receive,
        send,
    )
    assert seen == [b"first", b"last"], sent
    assert sent[0]["status"] == 200


@pytest.mark.asyncio
async def test_aborted_input_and_limits():
    from tigrbl_atoms.atoms.transport.http_bytes import HttpBytes

    events = iter(
        [
            dict(type="http.request", body=b"one", more_body=True),
            dict(type="http.disconnect"),
        ]
    )

    async def receive():
        return next(events)

    stream = HttpBytes(receive, TransferSpec())
    assert await anext(stream) == b"one"
    with pytest.raises(ConnectionError):
        await anext(stream)
    assert not stream.finished

    async def oversized():
        return dict(type="http.request", body=b"data")

    with pytest.raises(ValueError):
        await anext(HttpBytes(oversized, TransferSpec(max_transfer_bytes=3)))


async def request(app, path, method):
    messages = []
    pieces = iter([b"first", b"last"])

    async def receive():
        chunk = next(pieces)
        return dict(type="http.request", body=chunk, more_body=chunk == b"first")

    async def send(event):
        messages.append(event)

    await app(
        dict(
            type="http",
            method=method,
            scheme="http",
            http_version="1.1",
            path=path,
            headers=[],
            query_string=b"",
            state={},
        ),
        receive,
        send,
    )
    assert messages[0]["status"] == 200, messages
    return b"".join(m.get("body", b"") for m in messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("router", [True, False])
async def test_public_surface(router):
    from tigrbl import TigrblRouter

    app = TigrblApp()
    owner = TigrblRouter() if router else app
    data = {}

    @owner.upload("/files/{key}", carriers=("http", "ws", "webtransport"))
    async def store(ctx):
        data[ctx.path_params["key"]] = [part async for part in ctx.stream]
        return {"stored": True}

    @owner.download("/files/{key}")
    async def fetch(ctx):
        for chunk in data[ctx.path_params["key"]]:
            yield chunk

    if router:
        app.include_router(owner)
    assert b"stored" in await request(app, "/files/x", "POST")
    assert await request(app, "/files/x", "GET") == b"firstlast"


@pytest.mark.asyncio
async def test_table_transfer():
    from tigrbl import ops
    from tigrbl.factories.engine import mem
    from tigrbl.orm.mixins import GUIDPk
    from tigrbl.orm.tables import TableBase
    from tigrbl.types import Column, String

    data = []

    async def store(ctx):
        async for part in ctx.stream:
            data.append(part)
        return {"stored": True}

    async def fetch(ctx):
        for chunk in data:
            yield chunk

    class Artifact(TableBase, GUIDPk):
        __tablename__ = "transfer_test_artifacts"
        __allow_unmapped__ = True
        name = Column(String, nullable=False)
        __tigrbl_ops__ = (ops.upload(handler=store), ops.download(handler=fetch))

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Artifact)
    app.initialize()
    path = "/artifact/9c994310-8a44-48b8-ad77-b8d93f9e994c/content"
    assert b"stored" in await request(app, path, "POST")
    assert await request(app, path, "GET") == b"firstlast"


@pytest.mark.asyncio
async def test_provider_backed_table():
    from io import BytesIO

    from tigrbl import EngineSpec, TransferSpec, ops
    from tigrbl.factories.engine import mem
    from tigrbl.orm.mixins import GUIDPk
    from tigrbl.orm.tables import TableBase
    from tigrbl.types import Column, String
    from tigrbl_engine_s3 import register

    class Client:
        data = {}

        def put_object(self, Key, Body, **kwargs):
            self.data[Key] = Body

        def get_object(self, Key, **kwargs):
            return {"Body": BytesIO(self.data[Key])}

        def unexpected(self, **kwargs):
            raise AssertionError("small transfer used multipart")

        create_multipart_upload = upload_part = complete_multipart_upload = (
            abort_multipart_upload
        ) = unexpected

    register()
    storage = EngineSpec(kind="s3", mapping={"client": Client(), "bucket": "test"})

    class Asset(TableBase, GUIDPk):
        __tablename__ = "transfer_test_assets"
        __allow_unmapped__ = True
        name = Column(String, nullable=False)
        __tigrbl_ops__ = (
            ops.upload(storage=storage),
            ops.download(storage=storage, transfer=TransferSpec(chunk_size=3)),
        )

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Asset)
    app.initialize()
    path = "/asset/9c994310-8a44-48b8-ad77-b8d93f9e994c/content"
    assert b"size" in await request(app, path, "POST")
    assert await request(app, path, "GET") == b"firstlast"


def test_binary_openapi():
    from tigrbl_concrete.system.docs.openapi.schema import openapi

    app = TigrblApp()

    @app.upload("/docs-files")
    async def save_bytes(ctx):
        async for chunk in ctx.stream:
            pass

    @app.download("/docs-files")
    async def load_bytes(ctx):
        yield b"bytes"

    spec = openapi(app)["paths"]["/docs-files"]
    assert "application/octet-stream" in spec["post"]["requestBody"]["content"]
    assert "application/octet-stream" in spec["get"]["responses"]["200"]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/fixed", "/items/{key}"])
async def test_compiled_http_transfer_owns_receive_once(monkeypatch, path):
    from tigrbl_atoms.atoms.transport import http_bytes

    readers = []
    original = http_bytes.HttpBytes

    def track(*args, **kwargs):
        reader = original(*args, **kwargs)
        readers.append(reader)
        return reader

    monkeypatch.setattr(http_bytes, "HttpBytes", track)
    app = TigrblApp()

    @app.post("/ordinary")
    async def ordinary():
        return {"ok": True}

    @app.upload(path)
    async def store(ctx):
        assert ctx.stream is readers[0]
        return {"size": sum([len(part) async for part in ctx.stream])}

    assert b"ok" in await request(app, "/ordinary", "POST")
    assert not readers
    assert b"9" in await request(app, path.replace("{key}", "x"), "POST")
    assert len(readers) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("buffered, supported", [(True, True), (True, False), (False, True), (False, False)])
async def test_http_response_buffer(buffered, supported):
    app = TigrblApp()
    sent = []
    key = "tigr.http.response.buffer"
    policy = TransferSpec(mode="buffered" if buffered else "incremental")

    @app.download("/export", transfer=policy)
    async def export(ctx):
        yield b"first"
        yield b"last"

    async def receive():
        return dict(type="http.request", body=b"", more_body=False)

    async def send(message):
        sent.append(message)

    await app(dict(type="http", method="GET", path="/export", scheme="http",
                   headers=[], query_string=b"", state={}, http_version="1.1",
                   extensions={key: {}} if supported else {}), receive, send)
    if buffered and not supported:
        assert sent[0]["status"] == 501, sent
        assert key not in sent[0]
        return
    assert sent[0]["status"] == 200, sent
    assert sent[0].get(key) is (True if buffered else None)
    assert all(key not in event for event in sent[1:])
    assert b"".join(event["body"] for event in sent[1:]) == b"firstlast"


def test_buffering_is_http_download_only():
    app = TigrblApp()
    policy = TransferSpec(mode="buffered")
    with pytest.raises(ValueError, match="HTTP-only"):
        app.upload("/upload", transfer=policy)
    with pytest.raises(ValueError, match="HTTP-only"):
        app.download("/download", carriers=("http", "ws"), transfer=policy)
