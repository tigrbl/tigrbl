import pytest
from tigrbl import Response, TigrblApp, ops
from tigrbl_core._spec import TransferSpec


@pytest.mark.asyncio
async def test_upload_executes_before_eof():
    seen = []

    async def upload(ctx):
        async for chunk in ctx.stream:
            seen.append(chunk)
        return Response(content=b"ok", media_type="application/octet-stream")

    app = TigrblApp(ops=(ops.upload(path="/upload", handler=upload),))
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


async def request(app, path, method, *, expected=200):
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
    assert messages[0]["status"] == expected, messages
    return b"".join(m.get("body", b"") for m in messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("router", [True, False])
async def test_public_surface(router):
    from tigrbl import TigrblRouter

    data = {}

    async def store(ctx):
        data[ctx.path_params["key"]] = [part async for part in ctx.stream]
        return {"stored": True}

    async def fetch(ctx):
        for chunk in data[ctx.path_params["key"]]:
            yield chunk

    declarations = (
        ops.upload(
            path="/files/{key}", carriers=("http", "ws", "webtransport"), handler=store
        ),
        ops.download(path="/files/{key}", handler=fetch),
    )
    if router:
        app = TigrblApp()
        app.include_router(TigrblRouter(ops=declarations))
    else:
        app = TigrblApp(ops=declarations)
    from tigrbl_concrete._mapping.bound_ops import bound_operations

    assert {
        (op.target, binding.proto)
        for op, binding in bound_operations(app)
        if op.transfer
    } == {
        ("upload", "http.rest"),
        ("upload", "ws"),
        ("upload", "webtransport"),
        ("download", "http.rest"),
    }
    assert b"stored" in await request(app, "/files/x", "POST")
    assert await request(app, "/files/x", "GET") == b"firstlast"


@pytest.mark.asyncio
async def test_table_transfer():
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
    assert {(op.target, op.exchange) for op in Artifact.ops.all if op.transfer} == {
        ("upload", "client_stream"),
        ("download", "server_stream"),
    }
    path = "/artifact/9c994310-8a44-48b8-ad77-b8d93f9e994c/content"
    assert b"stored" in await request(app, path, "POST")
    assert await request(app, path, "GET") == b"firstlast"


@pytest.mark.asyncio
async def test_provider_backed_table():
    from io import BytesIO

    from tigrbl import EngineSpec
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
            ops.upload(engine=storage),
            ops.download(engine=storage, transfer=TransferSpec(chunk_size=3)),
        )

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Asset)
    app.initialize()
    path = "/asset/9c994310-8a44-48b8-ad77-b8d93f9e994c/content"
    assert b"size" in await request(app, path, "POST")
    assert await request(app, path, "GET") == b"firstlast"

    direct = TigrblApp(
        ops=(
            ops.upload(path="/objects/{key}", engine=storage),
            ops.download(path="/objects/{key}", engine=storage),
        )
    )
    assert b"size" in await request(direct, "/objects/test", "POST")
    assert await request(direct, "/objects/test", "GET") == b"firstlast"


def test_binary_openapi():
    from tigrbl_concrete.system.docs.openapi.schema import openapi

    async def save_bytes(ctx):
        async for chunk in ctx.stream:
            pass

    async def load_bytes(ctx):
        yield b"bytes"

    app = TigrblApp(
        ops=(
            ops.upload(path="/docs-files", handler=save_bytes),
            ops.download(path="/docs-files", handler=load_bytes),
        )
    )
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

    async def store(ctx):
        assert ctx.stream is readers[0]
        return {"size": sum([len(part) async for part in ctx.stream])}

    app = TigrblApp(ops=(ops.upload(path=path, handler=store),))

    @app.post("/ordinary")
    async def ordinary():
        return {"ok": True}

    assert b"ok" in await request(app, "/ordinary", "POST")
    assert not readers
    assert b"9" in await request(app, path.replace("{key}", "x"), "POST")
    assert len(readers) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "buffered, supported", [(True, True), (True, False), (False, True), (False, False)]
)
async def test_http_response_buffer(buffered, supported):
    sent = []
    key = "tigr.http.response.buffer"
    policy = TransferSpec(mode="buffered" if buffered else "incremental")

    async def export(ctx):
        yield b"first"
        yield b"last"

    async def receive():
        return dict(type="http.request", body=b"", more_body=False)

    async def send(message):
        sent.append(message)

    app = TigrblApp(
        ops=(ops.download(path="/export", handler=export, transfer=policy),)
    )
    await app(
        dict(
            type="http",
            method="GET",
            path="/export",
            scheme="http",
            headers=[],
            query_string=b"",
            state={},
            http_version="1.1",
            extensions={key: {}} if supported else {},
        ),
        receive,
        send,
    )
    if buffered and not supported:
        assert sent[0]["status"] == 501, sent
        assert key not in sent[0]
        return
    assert sent[0]["status"] == 200, sent
    assert sent[0].get(key) is (True if buffered else None)
    assert all(key not in event for event in sent[1:])
    assert b"".join(event["body"] for event in sent[1:]) == b"firstlast"


def test_buffering_is_http_download_only():
    policy = TransferSpec(mode="buffered")
    with pytest.raises(ValueError, match="HTTP-only"):
        ops.upload(path="/upload", handler=bytes, transfer=policy)
    with pytest.raises(ValueError, match="HTTP-only"):
        ops.download(
            path="/download", handler=bytes, carriers=("http", "ws"), transfer=policy
        )


@pytest.mark.asyncio
async def test_mounted_transfer_preserves_alias_and_target():
    from tigrbl import TigrblRouter
    from tigrbl_concrete._mapping.bound_ops import bound_operations

    async def fetch(ctx):
        yield ctx.path_params["key"].encode()

    op = ops.download(alias="export_file", path="/files/{key}", handler=fetch)
    app = TigrblApp()
    app.include_router(TigrblRouter(ops=(op,)), prefix="/v1")
    assert await request(app, "/v1/files/a", "GET") == b"a"
    assert [
        (spec.alias, spec.target, binding.path)
        for spec, binding in bound_operations(app)
        if spec.transfer
    ] == [("export_file", "download", "/v1/files/{key}")]


def test_unmounted_transfer_requires_path():
    async def store(ctx):
        pass

    with pytest.raises(ValueError, match="path or explicit bindings"):
        TigrblApp(ops=(ops.upload(handler=store),))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["buffered", "incremental"])
@pytest.mark.parametrize("named", [True, False])
async def test_transfer_lifecycle(mode, named, monkeypatch):
    from io import BytesIO
    from tigrbl import EngineSpec, TigrblRouter
    from tigrbl_concrete._concrete.engine_resolver import register_engine
    from tigrbl_engine_s3 import register
    from tigrbl_engine_s3.session import S3Session

    events = []

    class Client:
        def put_object(self, Body, **kwargs):
            events.append("publish")
            self.data = Body

        def get_object(self, **kwargs):
            return {"Body": BytesIO(self.data)}

        def unexpected(self, **kwargs):
            raise AssertionError("unexpected multipart")

        create_multipart_upload = upload_part = complete_multipart_upload = (
            abort_multipart_upload
        ) = unexpected

    def trace(name):
        original = getattr(S3Session, name)

        async def wrapped(self, *args, **kwargs):
            events.append(name)
            return await original(self, *args, **kwargs)

        monkeypatch.setattr(S3Session, name, wrapped)

    for name in ("begin", "commit", "rollback", "close"):
        trace(name)
    register()
    engine = EngineSpec(kind="s3", mapping={"client": Client(), "bucket": "test"})
    if named:
        register_engine("transfer_" + mode, engine)
    opts = dict(engine_name="transfer_" + mode) if named else dict(engine=engine)
    policy = TransferSpec(mode=mode)
    app = TigrblApp()
    app.include_router(
        TigrblRouter(
            ops=(
                ops.upload(path="/files/{key}", transfer=policy, **opts),
                ops.download(path="/files/{key}", transfer=policy, **opts),
            )
        )
    )
    assert b"size" in await request(app, "/files/x", "POST")
    assert events == ["begin", "commit", "publish", "close"]
    events.clear()
    assert await request(app, "/files/x", "GET") == b"firstlast"
    assert events == ["begin", "commit", "close"]
    events.clear()
    limit = TransferSpec(
        mode=mode, chunk_size=4, max_buffer_bytes=8, max_transfer_bytes=8
    )
    limited = TigrblApp(ops=(ops.upload(path="/files/{key}", transfer=limit, **opts),))
    await request(limited, "/files/y", "POST", expected=400)
    assert events == ["begin", "rollback", "close"]
