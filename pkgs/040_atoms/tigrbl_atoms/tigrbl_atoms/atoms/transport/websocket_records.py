"""WebSocket message adapter for compiled record providers."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from tigrbl_core._spec.framing import WholeMessageFramingSpec
from tigrbl_core._spec.serialization import TextCodecSpec

from .bound_stream import BoundStream
from .record_stream import StreamInbox


def owns_socket_records(binding, handler):
    from ..session.websocket import WebSocketSession

    return (
        binding.proto in ("ws", "wss")
        and getattr(binding, "lifetime", None) is not None
        and binding.framing.kind != "jsonrpc"
        and not isinstance(handler, WebSocketSession)
    )


def link_socket_records(binding, *, plan=None):
    from tigrbl_framing import RecordPlan

    default = binding.record or binding.native_record()
    plans = {None: plan or RecordPlan.link(default)}
    for mapping in binding.subprotocols:
        protocol = getattr(mapping, "protocol", None)
        record = getattr(protocol, "record", None)
        if record is not None and record != default:
            plans[mapping.token] = RecordPlan.link(record)
    return dict(lifetime=binding.lifetime, socket_binding=binding, socket_records=plans)


@dataclass(frozen=True, slots=True)
class SocketSession:
    stream: BoundStream
    subprotocol: str | None
    run_streams: Callable


class LogicalStream(StreamInbox, BoundStream):
    """The selected application extension supplies the logical wire envelope."""

    capabilities = frozenset(("receive", "send", "finish"))

    def __init__(self, key, capacity, write):
        super().__init__(capacity)
        self.stream_id = key
        self.write = write
        self.finished = False

    async def receive(self):
        return await self.__anext__()

    async def send(self, value):
        if self.finished:
            raise RuntimeError("logical stream finished")
        await self.write(self.stream_id, value, False)

    async def finish(self):
        if not self.finished:
            self.finished = True
            await self.write(self.stream_id, None, True)


class SocketRecords(BoundStream):
    capabilities = frozenset(("receive", "send", "finish"))

    def __init__(self, env, row):
        self.env = env
        self.binding = row["socket_binding"]
        self.plans = row["socket_records"]
        self.reader = self.writer = None
        self.pending = deque()
        self.closed = False
        self.reading = False
        self.message = None
        state = env.scope.setdefault("state", {})
        self.trace = (
            state.setdefault("tigrbl_websocket_trace", [])
            if (
                state.get("tigrbl_websocket_trace_events")
                or getattr(env.scope["app"], "trace_sink", None) is not None
                or getattr(env.scope["app"], "trace_atoms", False)
            )
            else None
        )

    async def accept(self, channel):
        offered = self.env.scope.get("subprotocols", ())
        binding = self.binding
        tokens = tuple(getattr(s, "token", s) for s in binding.subprotocols)
        policy = binding.negotiation
        order, allowed = (
            (offered, tokens)
            if policy and policy.preference == "client"
            else (tokens, offered)
        )
        token = next((s for s in order if s in allowed), None)
        if token is None and (policy.required if policy else bool(tokens)):
            await self.finish(1002)
            return False
        plan = self.plans.get(token, self.plans[None])
        self.reader = plan.reader()
        self.writer = plan.new_framer()
        self.encode = plan.encode_body
        self.decode = plan.decode_body
        self.native = isinstance(plan.spec.record_framing, WholeMessageFramingSpec)
        self.text = (
            self.native
            and isinstance(plan.spec.codec, TextCodecSpec)
            and plan.spec.codec.encoding == "utf-8"
            and self.binding.framing.kind == "text"
        )
        self.subprotocol = token
        event = {"type": "websocket.accept"}
        if token:
            event["subprotocol"] = token
        await self.env.send(event)
        channel.state.update(accepted=True, selected_subprotocol=token)
        return True

    async def receive(self):
        if self.reading:
            raise RuntimeError("concurrent stream reads")
        self.reading = True
        try:
            while not self.pending:
                if self.closed:
                    raise StopAsyncIteration
                event = self.message = await self.env.receive()
                if event["type"] == "websocket.disconnect":
                    self.closed = True
                    self.pending.extend(
                        self.reader.plan.decode_body(data)
                        for data in self.reader.framer.finish()
                    )
                    continue
                if event["type"] != "websocket.receive":
                    raise ValueError("expected a WebSocket message")
                text, raw = event.get("text"), event.get("bytes")
                if (text is None) == (raw is None) or (
                    text is not None and not isinstance(text, str)
                ):
                    raise ValueError("expected one WebSocket payload")
                data = text.encode("utf-8") if isinstance(text, str) else raw
                if not isinstance(data, bytes):
                    raise ValueError("invalid WebSocket payload")
                if self.trace is not None:
                    self.trace.append({"type": event["type"], "size": len(data)})
                if self.native:
                    if len(data) > self.reader.framer.limit:
                        raise ValueError("record exceeds maximum size")
                    return self.decode(data)
                values = self.reader.feed(data)
                if len(values) == 1:
                    return values[0]
                self.pending.extend(values)
            return self.pending.popleft()
        finally:
            self.reading = False

    async def send(self, value):
        if self.closed:
            raise RuntimeError("stream closed")
        data = self.writer.frame(self.encode(value))
        event = {"type": "websocket.send"}
        if self.text:
            event["text"] = data.decode("utf-8")
        else:
            event["bytes"] = data
        if self.trace is not None:
            self.trace.append({"type": event["type"], "size": len(data)})
        await self.env.send(event)

    async def finish(self, code=1000):
        if not self.closed:
            self.closed = True
            self.pending.clear()
            await self.env.send({"type": "websocket.close", "code": code})

    def release(self):
        self.pending.clear()
        self.closed = True
        if self.reader is not None:
            self.reader.framer.abort()
        if self.writer is not None:
            self.writer.abort()
