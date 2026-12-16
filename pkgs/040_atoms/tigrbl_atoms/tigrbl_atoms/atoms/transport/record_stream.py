"""Bound record I/O. The kernel owns the receive pump and task lifetimes."""

import asyncio
from collections import deque
from dataclasses import replace

from .bound_stream import BoundStream
from .asgi_channel import webtransport_data_sender
from .asgi._asgi_webtransport import (
    _run_webtransport_hooks,
    _trace_webtransport_event,
    _webtransport_scope_state,
    validate_webtransport_event_payload,
)


_EMPTY = object()


class StreamInbox:
    """Single reader, bounded FIFO. A cancelled waiter leaves its item available."""

    def __init__(self, capacity):
        self.capacity = capacity
        self._pending = deque()
        self.pull = None
        self._reading = False
        self._waiter = None
        self._slot = _EMPTY
        self.ended = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._waiter is not None or self._reading:
            raise RuntimeError("concurrent stream reads")
        if self.pull is not None and self._slot is _EMPTY and not self.ended:
            self._reading = True
            try:
                while self._slot is _EMPTY and not self.ended:
                    await self.pull()
            finally:
                self._reading = False
        if self._slot is _EMPTY:
            if self.ended:
                raise StopAsyncIteration
            self._waiter = asyncio.get_running_loop().create_future()
            try:
                await self._waiter
            finally:
                self._waiter = None
            if self._slot is _EMPTY:
                raise StopAsyncIteration
        item = self._slot
        self._slot = self._pending.popleft() if self._pending else _EMPTY
        return item

    def full(self):
        return self._slot is not _EMPTY and len(self._pending) + 1 >= self.capacity

    def offer(self, item):
        if self.ended:
            raise RuntimeError("stream ended")
        if self._slot is _EMPTY:
            self._slot = item
            self._wake()
        elif self.full():
            raise BufferError("stream receive queue exhausted")
        else:
            self._pending.append(item)

    def _wake(self):
        if self._waiter is not None and not self._waiter.done():
            self._waiter.set_result(None)

    def end(self, *, discard=False):
        if discard:
            self._slot = _EMPTY
            self._pending.clear()
        self.ended = True
        self.pull = None
        self._wake()


_CHUNK_KEYS = frozenset(
    (
        "type",
        "stream_id",
        "session_id",
        "stream_direction",
        "stream_initiator",
        "framing",
        "data",
        "bytes",
        "more",
    )
)


def bind_stream_chunk(event, session_id):
    """Normalize one owned record chunk after the kernel selects its lane."""
    if type(event.get("more")) is not bool:
        raise ValueError("expected Boolean more")
    if event.get("stream_initiator", "client") != "client":
        raise ValueError("expected a client-initiated stream")
    if event.get("framing", "bytes") not in ("bytes", "binary"):
        raise ValueError("expected byte framing")
    event = dict(event, framing="bytes", session_id=session_id)
    data = event.get("data", event.get("bytes", b""))
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("expected stream bytes")
    return event, data


class RecordStream(StreamInbox, BoundStream):
    """One independently framed peer stream, with separate receive and send FIN."""

    def __init__(self, env, ctx, event, factories, capacity):
        super().__init__(capacity)
        self.env = env
        self.ctx = ctx
        self.shared = _webtransport_scope_state(env)
        self.session = ctx["channel"].state["webtransport_session"]
        self.stream_id = event["stream_id"]
        self.bidi = event.get("stream_direction", "bidi") == "bidi"
        self.factories = factories
        self.flow = factories.states[self.stream_id]
        self.feed = factories.active[self.stream_id][1].feed
        self.lane = self.session.streams[str(self.stream_id)]
        self.projection = dict(ctx["channel_event_projection"])
        # Optional lane annotations belong to the individual event.
        for key in ("lane_id", "stream_ordinal", "stream_id_width"):
            self.projection.pop(key, None)
        self.observed = self.shared.get("_trace_events", True) or bool(
            self.shared.get("_bound_hooks")
        )
        self.capabilities = frozenset(
            ("receive", "send", "flush", "finish", "cancel")
            if self.bidi
            else ("receive", "cancel")
        )
        self._output = self.lane.bind_output(
            event["session_id"], self.stream_id, "bytes"
        )
        self.encode = factories.bind_encoder(self.stream_id) if self.bidi else None
        self.data_send = (
            webtransport_data_sender(env.send)
            if self.bidi and not self.observed
            else None
        )
        self.receive_record = None
        self.on_close = None
        self.closed = False

    def bound_chunk(self, event):
        """The pump already checked session, ID, ownership, bytes and more."""
        return (
            not self.session.closed
            and not self.lane.receive_closed
            and type(event.get("stream_direction")) is str
            and event["stream_direction"] == self.lane.stream_direction
            and _CHUNK_KEYS.issuperset(event)
        )

    async def observe(self, event):
        """Reuse the bound lane without entering another operation context."""
        kind = event["type"]
        # The pump checks session, stream ID, ownership, payload, and Boolean more.
        if self.lane.receive_closed:
            raise ValueError("stream receive side closed")
        if self.bound_chunk(event):
            projection = self.projection
            self.session.advance_stream(self.lane, kind, "receive", event)
        else:
            projection = validate_webtransport_event_payload(
                event=kind, channel="receive", payload=event
            )
            self.session.advance_event(
                event=kind, channel="receive", payload=event, projection=projection
            )
        self.shared["last_event_type"] = kind
        if self.observed:
            await self._notify(event, "receive", "ctx.channel_message", projection)

    async def _notify(self, event, direction, phase, projection):
        metadata = _trace_webtransport_event(
            self.shared,
            direction=direction,
            phase=phase,
            message=event,
            projection=projection,
        )
        await _run_webtransport_hooks(
            self.shared, self.ctx, direction=direction, message=event, metadata=metadata
        )

    async def cancel(self):
        """Release this local consumer without claiming a peer reset."""
        self.abort()

    async def receive(self):
        return await self.__anext__()

    async def _write(self, data, more):
        if not self.bidi or self.closed or self.lane.send_closed:
            raise RuntimeError("stream is not writable")
        event = dict(self._output, data=data, more=more)
        self.session.advance_stream(self.lane, event["type"], "send", event)
        if self.observed:
            await self._notify(event, "send", "transport.emit", self.projection)
        await self.env.send(event)

    async def send(self, value):
        state = self.flow
        if (
            self.closed
            or state.send_finished
            or state is not self.factories.states.get(self.stream_id)
        ):
            raise RuntimeError("stream closed")
        if not self.bidi:
            raise RuntimeError("stream is receive-only")
        data = self.encode(value)
        if state.pipeline and not data:
            return
        if self.data_send is None:
            await self._write(data, True)
            return
        if self.lane.send_closed:
            raise RuntimeError("stream is not writable")
        self.session.advance_data_send(self.lane)
        event = self._output.copy()
        event["data"] = data
        event["more"] = True
        await self.data_send(event)

    async def flush(self):
        if not self.bidi or self.closed or self.flow.send_finished:
            raise RuntimeError("stream is not writable")
        data = self.factories.drain(self.stream_id)
        if data:
            await self._write(data, True)

    async def finish(self):
        state = self.factories.states.get(self.stream_id)
        if (
            self.bidi
            and not self.closed
            and state is not None
            and not state.send_finished
        ):
            trailer = (
                self.factories.drain(self.stream_id, final=True)
                if state.pipeline
                else b""
            )
            state.send_finished = True
            await self._write(trailer, False)
        if self.ended and self.on_close is not None:
            self.abort()

    def abort(self):
        if self.closed:
            return
        self.closed = True
        self.receive_record = None
        self.session.close_stream(str(self.stream_id))
        self.end(discard=True)
        if self.on_close is not None:
            self.on_close(self.stream_id, None)
        self.factories.release(self.stream_id)


class RawByteStream(RecordStream):
    """Transport fragments have no independent identity or record prefix."""

    def __init__(self, env, ctx, event, factories, capacity, policy):
        super().__init__(env, ctx, event, factories, capacity)
        self.policy = policy
        self.buffered = self.bytes_received = 0
        self.feed = self._raw_chunks

    def _raw_chunks(self, data, *, final):
        if not data:
            return ()
        self.bytes_received += len(data)
        self.buffered += len(data)
        if self.buffered > self.policy.max_buffer_bytes:
            raise BufferError("transfer buffer full")
        if (
            self.policy.max_transfer_bytes is not None
            and self.bytes_received > self.policy.max_transfer_bytes
        ):
            raise ValueError("transfer too large")
        return (bytes(data),)

    async def __anext__(self):
        item = await super().__anext__()
        self.buffered -= len(item)
        return item


def record_context(ctx):
    """Split coalesced records without replaying the transport event or hooks."""
    temp = ctx["temp"]
    channel = ctx["channel"]
    return dict(
        ctx,
        temp={
            key: dict(value) if isinstance(value, dict) else value
            for key, value in temp.items()
        },
        channel=replace(
            channel,
            headers=dict(channel.headers),
            query={k: list(v) for k, v in channel.query.items()},
            path_params=dict(channel.path_params),
            state=dict(channel.state),
        ),
    )
