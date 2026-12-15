import pytest
from tigrbl import TigrblApp, Response
from tigrbl_core._spec import TransferSpec


@pytest.mark.asyncio
async def test_upload_executes_before_eof():
    seen = []
    app = TigrblApp()

    async def upload(ctx):
        async for chunk in ctx.stream:
            seen.append(chunk)
        return Response(content=b"ok",media_type="application/octet-stream")

    upload.__tigrbl_transfer__ = TransferSpec()
    app.post("/upload")(upload)
    events = iter((b"first", b"last"))
    sent = []
    async def receive():
        data = next(events)
        if data == b"last":
            assert seen == [b"first"]
        return dict(type="http.request",body=data,more_body=data==b"first")
    async def send(message):
        sent.append(message)
    await app(dict(type="http",method="POST",scheme="http",path="/upload",headers=[],query_string=b"",state={},http_version="1.1"),receive,send)
    assert seen == [b"first", b"last"], sent
    assert sent[0]["status"] == 200


@pytest.mark.asyncio
async def test_aborted_input_and_limits():
    from tigrbl_atoms.atoms.transport.http_bytes import HttpBytes

    events = iter([dict(type="http.request",body=b"one",more_body=True),dict(type="http.disconnect")])
    async def receive():
        return next(events)
    stream = HttpBytes(receive,TransferSpec())
    assert await anext(stream) == b"one"
    with pytest.raises(ConnectionError):
        await anext(stream)
    assert not stream.finished
    async def oversized():
        return dict(type="http.request",body=b"data")
    with pytest.raises(ValueError):
        await anext(HttpBytes(oversized,TransferSpec(max_transfer_bytes=3)))
