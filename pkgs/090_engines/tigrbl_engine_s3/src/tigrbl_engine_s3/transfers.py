"""One in-flight S3 request per transfer. SDK methods are synchronous."""

import asyncio
from contextvars import copy_context
from functools import partial

PART_SIZE = 5 * 1024 * 1024


async def _sdk(call, *args, **kwargs):
    # A cancelled worker still owns the SDK body. Join before closing or
    # aborting. Keep context propagation without scheduling another task.
    if kwargs:
        call = partial(call, **kwargs)
    task = asyncio.get_running_loop().run_in_executor(None, copy_context().run, call, *args)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class MultipartWriter:
    def __init__(self, engine, key, *, transactional=False):
        self.transactional = transactional
        self.sealed = False
        self.engine = engine
        self.params = dict(Bucket=engine.bucket, Key=engine.object_key(key))
        self.parts = []
        self.pending = bytearray()
        self.closed = False
        self.total = 0

    def _send_part(self):
        if len(self.parts) >= 10000:
            raise ValueError("multipart part limit exceeded")
        client = self.engine.client
        if "UploadId" not in self.params:
            response = client.create_multipart_upload(
                **self.params, **self.engine.put_options
            )
            self.params["UploadId"] = response["UploadId"]
        number = len(self.parts) + 1
        result = client.upload_part(
            **self.params, PartNumber=number, Body=bytes(self.pending)
        )
        self.parts.append(dict(PartNumber=number, ETag=result["ETag"]))
        self.pending.clear()

    async def write(self, chunk):
        if self.closed or self.sealed:
            raise ValueError("writer closed")
        data = memoryview(chunk)
        self.total += len(data)
        while data:
            size = min(PART_SIZE - len(self.pending), len(data))
            self.pending.extend(data[:size])
            data = data[size:]
            if len(self.pending) == PART_SIZE:
                await _sdk(self._send_part)

    def _publish(self):
        if not self.parts:
            self.engine.put_key(self.params["Key"], bytes(self.pending))
        else:
            if self.pending:
                self._send_part()
            self.engine.client.complete_multipart_upload(
                **self.params, MultipartUpload={"Parts": self.parts}
            )
        self.closed = True
        self.pending.clear()

    async def finish(self):
        if self.closed or self.sealed:
            raise ValueError("writer closed")
        self.sealed = True
        if not self.transactional:
            await self.publish()
        return {"size": self.total}

    async def publish(self):
        if not self.sealed or self.closed:
            raise RuntimeError("multipart writer is incomplete or closed")
        await _sdk(self._publish)

    async def abort(self):
        if self.closed:
            return
        self.closed = True
        self.pending.clear()
        if "UploadId" in self.params:
            await _sdk(self.engine.client.abort_multipart_upload, **self.params)


async def read_object(engine, key, chunk_size):
    fields = dict(Bucket=engine.bucket, Key=engine.object_key(key))
    body = None

    def read_chunk():
        nonlocal body
        if body is None:
            body = engine.client.get_object(**fields)["Body"]
        chunk = body.read(chunk_size)
        if not chunk:
            finished, body = body, None
            finished.close()
        return chunk

    try:
        while chunk := await _sdk(read_chunk):
            yield chunk
    finally:
        if body is not None:
            await _sdk(body.close)
