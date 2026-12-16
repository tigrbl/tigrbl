"""Version 1 binary transfer protocol. One compiled operation per logical lane."""

import asyncio
from struct import Struct

from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.transport.record_stream import record_context
from tigrbl_atoms.atoms.transport.websocket_records import LogicalStream

_HEADER = Struct("!IB")
_OPEN, _DATA, _FIN, _CANCEL, _CREDIT, _ERROR = range(6)


class TransferLane(LogicalStream):
    async def __anext__(self):
        chunk = await super().__anext__()
        self.buffered -= len(chunk)
        self.bytes_received += len(chunk)
        if not self.ended:
            self.consumed += 1
            if self.consumed >= self.grant:
                # Publish only consumed slots. Never exceed the initial window.
                self.credit += self.consumed
                self.consumed = 0
                await self.control(self.stream_id, _CREDIT, self.grant_bytes)
        return chunk


async def serve_transfers(socket, ctx, policy, execute):
    lanes = {}
    tasks = {}
    lock = asyncio.Lock()
    capacity = min(255, policy.max_buffer_bytes // policy.chunk_size)

    grant = max(1, capacity // 2)
    grant_bytes = bytes([grant])

    segmented = (
        socket.native and not socket.text and socket.trace is None
        and "tigr.websocket.segments" in socket.env.scope.get("extensions", {})
    )

    async def control(key, kind, data=b""):
        async with lock:
            if segmented and kind == _DATA and len(data) >= 4096:
                if socket.closed:
                    raise RuntimeError("stream closed")
                if len(data) + _HEADER.size > socket.writer.limit:
                    raise ValueError("record exceeds maximum size")
                await socket.env.send({"type": "websocket.send", "bytes": (_HEADER.pack(key, kind), data)})
            else:
                await socket.send(_HEADER.pack(key, kind) + data)

    async def write(key, value, final):
        if final:
            await control(key, _FIN)
        else:
            if not isinstance(value, (bytes, memoryview)) or len(value) > policy.chunk_size:
                raise ValueError("invalid output chunk")
            await control(key, _DATA, value)

    async def run(lane):
        current = record_context(ctx)
        current["temp"]["identity"] = invocation_identity(
            ctx["temp"]["identity"], websocket=True
        )
        current["temp"]["_long_lived"] = True
        current["channel"].state["transport_sent"] = True
        current["stream"] = lane
        try:
            await execute(current)
            if not lane.ended or lane.buffered:
                raise ValueError("handler returned before complete input")
            await lane.finish()
        except Exception:
            await control(lane.stream_id, _ERROR)

    def release(task):
        key = tasks.pop(task)
        lanes.pop(key).end(discard=True)
        if not task.cancelled():
            task.exception()

    try:
        async for packet in socket:
            if len(packet) < _HEADER.size or socket.message.get("text") is not None:
                raise ValueError("expected binary transfer envelope")
            key, kind = _HEADER.unpack_from(packet)
            data = packet[_HEADER.size :]
            if kind == _OPEN:
                if key in lanes or len(lanes) >= 16 or data:
                    raise ValueError("invalid transfer open")
                lane = lanes[key] = TransferLane(key, capacity, write)
                lane.borrowed_output = segmented
                lane.credit = capacity
                lane.grant = grant
                lane.grant_bytes = grant_bytes
                lane.consumed = 0
                lane.control = control
                lane.bytes_received = lane.buffered = 0
                await control(key, _CREDIT, bytes([capacity]))
                lane.task = asyncio.create_task(run(lane))
                tasks[lane.task] = key
                lane.task.add_done_callback(release)
                continue
            lane = lanes.get(key)
            if lane is None:
                raise ValueError("unknown transfer")
            if kind == _CANCEL and not data:
                lane.task.cancel()
            elif kind == _FIN and not data and not lane.ended:
                lane.end()
            elif (
                kind == _DATA
                and lane.credit
                and not lane.ended
                and len(data) <= policy.chunk_size
            ):
                lane.buffered += len(data)
                if (
                    policy.max_transfer_bytes is not None
                    and lane.buffered + lane.bytes_received > policy.max_transfer_bytes
                ):
                    lane.task.cancel()
                    await control(key, _ERROR)
                    continue
                lane.credit -= 1
                lane.offer(data)
            else:
                raise ValueError("invalid transfer envelope or exhausted credit")
    finally:
        pending = list(tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
