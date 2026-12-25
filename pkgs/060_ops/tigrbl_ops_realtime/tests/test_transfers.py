import asyncio
from types import SimpleNamespace

import pytest
from tigrbl_ops_realtime.transfers import read_transfer, write_transfer


@pytest.mark.asyncio
async def test_commit_only_on_eof():
    log = []

    class Writer:
        async def write(self, chunk):
            log.append(chunk)

        async def abort(self):
            log.append("abort")

        async def finish(self):
            log.append("finish")
            return 1

    async def source(fail):
        yield b"a"
        assert log[-1] == b"a"
        if fail:
            raise asyncio.CancelledError

    assert await write_transfer(source(False), Writer()) == 1
    with pytest.raises(asyncio.CancelledError):
        await write_transfer(source(True), Writer())
    assert log == [b"a", "finish", b"a", "abort"]


@pytest.mark.asyncio
async def test_reader_closed_on_early_exit():
    closed = []

    async def source():
        try:
            yield b"a"
            yield b"b"
        finally:
            closed.append(True)

    rows = read_transfer(
        source(), SimpleNamespace(max_buffer_bytes=2, max_transfer_bytes=1)
    )
    assert await anext(rows) == b"a"
    await rows.aclose()
    assert closed == [True]
