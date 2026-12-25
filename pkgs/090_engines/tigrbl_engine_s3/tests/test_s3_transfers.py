import io

import pytest
from tigrbl_engine_s3 import s3_engine
from tigrbl_engine_s3.transfers import PART_SIZE


class Client:
    aborted = False

    def __init__(self):
        self.parts = []

    def create_multipart_upload(self, **params):
        return {"UploadId": "1"}

    def upload_part(self, **params):
        self.parts.append(params["Body"])
        return {"ETag": str(len(self.parts))}

    def complete_multipart_upload(self, **params):
        assert len(params["MultipartUpload"]["Parts"]) == len(self.parts)
        self.data = b"".join(self.parts)

    def abort_multipart_upload(self, **params):
        self.aborted = True

    def put_object(self, **params):
        self.data = params["Body"]

    def get_object(self, **params):
        self.body = io.BytesIO(self.data)
        return {"Body": self.body}


@pytest.mark.asyncio
async def test_multipart():
    client = Client()
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    writer = db.open_writer("object")
    await writer.write(b"x" * PART_SIZE)
    assert len(client.parts) == 1 and not hasattr(client, "data")
    await writer.write(b"tail")
    assert await writer.finish() == {"size": PART_SIZE + 4}
    source = db.open_reader("object", chunk_size=7)
    assert await anext(source) == b"x" * 7
    await source.aclose()
    assert client.body.closed
    assert client.data.endswith(b"tail")
    writer = db.open_writer("cancel")
    await writer.write(b"x" * PART_SIZE)
    await writer.abort()
    assert client.aborted
    await db.open_writer("empty").finish()
    assert client.data == b""


def test_opt_in_capabilities():
    from types import SimpleNamespace

    from tigrbl_engine_s3 import _Registration

    spec = SimpleNamespace(mapping={"client": Client()})
    assert len(list(_Registration().operation_bindings(spec=spec, table="blob"))) == 4
    spec.mapping["client"] = object()
    assert not list(_Registration().operation_bindings(spec=spec, table="blob"))


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["commit", "rollback", "close"])
async def test_multipart_transaction(end):
    client = Client()
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    await db.begin()
    writer = db.open_writer("object")
    await writer.write(b"x" * PART_SIZE)
    await writer.finish()
    assert not hasattr(client, "data")
    await getattr(db, end)()
    assert hasattr(client, "data") == (end == "commit")
    assert client.aborted == (end != "commit")


@pytest.mark.asyncio
async def test_failed_multipart_commit_aborts_on_rollback():
    class Failed(Client):
        def complete_multipart_upload(self, **params):
            raise OSError("unavailable")

    client = Failed()
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    await db.begin()
    writer = db.open_writer("object")
    await writer.write(b"x" * PART_SIZE)
    await writer.finish()
    with pytest.raises(OSError):
        await db.commit()
    await db.rollback()
    assert client.aborted
    assert not hasattr(client, "data")


@pytest.mark.asyncio
async def test_first_read_cancellation_waits_for_worker_before_close():
    import asyncio
    import threading

    started = asyncio.Event()
    resume = threading.Event()
    loop = asyncio.get_running_loop()
    events = []

    class Body:
        def read(self, size):
            loop.call_soon_threadsafe(started.set)
            assert resume.wait(timeout=5)
            events.append("read")
            return b"x"

        def close(self):
            events.append("close")

    client = Client()
    client.get_object = lambda **params: {"Body": Body()}
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    source = db.open_reader("x")
    request = asyncio.create_task(anext(source))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        request.cancel()
        await asyncio.sleep(0)
        assert not events
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert events == ["read", "close"]
    await db.close()


@pytest.mark.asyncio
async def test_session_identity_format_and_independent_event_snapshots():
    from uuid import UUID, RFC_4122

    _, factory = s3_engine(mapping={"client": Client(), "bucket": "test"})
    db = factory()
    await db.begin()
    transaction = db.transaction_id
    await db.flush()
    await db.commit()
    ids = {db.engine_session_id, transaction, db.flush_events()[0]["flush_id"]}
    assert len(ids) == 3
    for value in ids:
        parsed = UUID(value)
        assert parsed.hex == value and parsed.version == 4 and parsed.variant == RFC_4122
    db.transaction_events()[0].clear()
    assert db.transaction_events()[0]["transaction_id"] == transaction
    await db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("budget,reads", [(4, 2), (8, 3), (16, 5), (64, 5)])
async def test_reader_batches_only_after_first_chunk_and_within_budget(budget, reads):
    client = Client()
    client.data = bytes(range(64))
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    source = db.open_reader("x", chunk_size=4, max_buffer_bytes=budget)
    assert await anext(source) == client.data[:4]
    assert client.body.tell() == 4
    assert await anext(source) == client.data[4:8]
    assert client.body.tell() == reads * 4
    await source.aclose()
    assert client.body.closed
    await db.close()


@pytest.mark.asyncio
async def test_reader_preserves_partial_tail_and_closes_at_eof():
    client = Client()
    client.data = bytes(range(43))
    _, factory = s3_engine(mapping={"client": client, "bucket": "test"})
    db = factory()
    source = db.open_reader("x", chunk_size=4, max_buffer_bytes=16)
    assert b"".join([part async for part in source]) == client.data
    assert client.body.closed
    await db.close()
