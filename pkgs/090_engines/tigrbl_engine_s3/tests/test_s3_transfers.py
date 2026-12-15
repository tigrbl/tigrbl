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
