"""Bound record I/O. The kernel owns the receive pump and task lifetimes."""

import asyncio
from dataclasses import replace

from .asgi._asgi_send import emit_stream_event
from .asgi._asgi_webtransport import (
    _run_webtransport_hooks,
    _trace_webtransport_event,
    _webtransport_scope_state,
    validate_webtransport_event_payload,
)


class StreamInbox:
    def __init__(self, capacity):
        self.queue = asyncio.Queue(capacity)
        self.ended = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.ended and self.queue.empty():
            raise StopAsyncIteration
        item = await self.queue.get()
        if item is _END:
            raise StopAsyncIteration
        return item

    def end(self, *, discard=False):
        if discard:
            while not self.queue.empty():
                self.queue.get_nowait()
        self.ended = True
        if self.queue.empty():
            self.queue.put_nowait(_END)


_END = object()


class RecordStream(StreamInbox):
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
        self.output = dict(
            type="webtransport.stream.send",
            stream_direction="bidi",
            stream_initiator="client",
            framing="bytes",
            stream_id=self.stream_id,
            session_id=event["session_id"],
        )
        self.on_close = None
        self.closed = False

    async def observe(self, event):
        """Reuse the bound lane without entering another operation context."""
        kind = event["type"]
        projection = validate_webtransport_event_payload(
            event=kind, channel="receive", payload=event
        )
        self.session.apply_event(
            event=kind, channel="receive", payload=event, projection=projection
        )
        self.shared["last_event_type"] = kind
        metadata = _trace_webtransport_event(
            self.shared,
            direction="receive",
            phase="ctx.channel_message",
            message=event,
            projection=projection,
        )
        await _run_webtransport_hooks(
            self.shared, self.ctx, direction="receive", message=event, metadata=metadata
        )

    async def receive(self):
        return await self.__anext__()

    async def _write(self, data, more):
        if not self.bidi or self.closed:
            raise RuntimeError("stream is not writable")
        await emit_stream_event(
            self.session,
            self.shared,
            self.ctx,
            self.env.send,
            dict(self.output, data=data, more=more),
        )

    async def send(self, value):
        state = self.factories.states.get(self.stream_id)
        if state is None or state.send_finished:
            raise RuntimeError("stream closed")
        if not self.bidi:
            raise RuntimeError("stream is receive-only")
        data = self.factories.encode(self.stream_id, value)
        await self._write(data, True)

    async def finish(self):
        state = self.factories.states.get(self.stream_id)
        if (
            self.bidi
            and not self.closed
            and state is not None
            and not state.send_finished
        ):
            state.send_finished = True
            await self._write(b"", False)
        if self.ended and self.on_close is not None:
            self.abort()

    def abort(self):
        if self.closed:
            return
        self.closed = True
        self.session.close_stream(str(self.stream_id))
        self.end(discard=True)
        if self.on_close is not None:
            self.on_close(self.stream_id, None)
        self.factories.release(self.stream_id)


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
