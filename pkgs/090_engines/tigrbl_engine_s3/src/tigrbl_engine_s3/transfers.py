"""One in-flight S3 request per transfer. SDK methods are synchronous."""

import asyncio
from contextvars import copy_context
from functools import partial
from io import BytesIO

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
        self.pending = BytesIO()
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
            **self.params, PartNumber=number, Body=self.pending.getvalue()
        )
        self.parts.append(dict(PartNumber=number, ETag=result["ETag"]))
        self.pending = BytesIO()

    async def write(self, chunk):
        if self.closed or self.sealed:
            raise ValueError("writer closed")
        data = memoryview(chunk)
        self.total += len(data)
        while data:
            size = min(PART_SIZE - self.pending.tell(), len(data))
            self.pending.write(data[:size])
            data = data[size:]
            if self.pending.tell() == PART_SIZE:
                await _sdk(self._send_part)

    def _publish(self):
        if not self.parts:
            self.engine.put_key(self.params["Key"], self.pending.getvalue())
        else:
            if self.pending.tell():
                self._send_part()
            self.engine.client.complete_multipart_upload(
                **self.params, MultipartUpload={"Parts": self.parts}
            )
        self.closed = True
        self.pending.close()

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
        self.pending.close()
        if "UploadId" in self.params:
            await _sdk(self.engine.client.abort_multipart_upload, **self.params)


async def read_object(engine, key, chunk_size, batch_size=1):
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

    def read_batch():
        chunks = []
        for _ in range(batch_size):
            chunk = read_chunk()
            if not chunk:
                break
            chunks.append(chunk)
            if len(chunk) < chunk_size:
                break
        return chunks

    try:
        # First-byte latency and cancellation are independent of batch size.
        first = await _sdk(read_chunk)
        if not first:
            return
        yield first
        del first
        if batch_size == 1:
            while chunk := await _sdk(read_chunk):
                yield chunk
        else:
            while body is not None:
                chunks = await _sdk(read_batch)
                for chunk in chunks:
                    yield chunk
                    del chunk
                del chunks
    finally:
        if body is not None:
            await _sdk(body.close)
