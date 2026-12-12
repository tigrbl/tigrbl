"""Common operation-facing stream interface. Each adapter owns its wire semantics."""


class BoundStream:
    """A single consumer. EOF raises StopAsyncIteration. Inspect capabilities before use."""

    __slots__ = ()
    capabilities = frozenset()

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.receive()

    async def receive(self):
        raise NotImplementedError("stream is not readable")

    async def send(self, value):
        raise NotImplementedError("stream is not writable")

    async def finish(self):
        raise NotImplementedError("finish is unavailable")

    async def reset(self, code=0):
        raise NotImplementedError("wire reset is unavailable")

    async def cancel(self):
        raise NotImplementedError("local cancellation is unavailable")


class WebSocketStream(BoundStream):
    capabilities = frozenset(("receive", "send", "finish"))

    def __init__(self, socket):
        self.socket = socket

    async def receive(self):
        if self.socket.closed:
            raise StopAsyncIteration
        event = await self.socket.receive()
        if event["type"] == "websocket.disconnect":
            self.socket.closed = True
            raise StopAsyncIteration
        if event.get("text") is not None:
            return event["text"]
        return bytes(event["bytes"])

    async def send(self, value):
        if self.socket.closed:
            raise RuntimeError("stream closed")
        if isinstance(value, str):
            await self.socket.send_text(value)
        elif isinstance(value, (bytes, bytearray, memoryview)):
            await self.socket.send_bytes(bytes(value))
        else:
            raise TypeError("expected text or bytes")

    async def finish(self):
        if not self.socket.closed:
            await self.socket.close()


class WebSocketStreams:
    __slots__ = ("_stream",)

    @property
    def stream(self):
        stream = getattr(self, "_stream", None)
        if stream is None:
            self._stream = stream = WebSocketStream(self)
        return stream


class HttpBodyStream(BoundStream):
    capabilities = frozenset(("send", "finish"))

    def __init__(self, send):
        self._send = send
        self.closed = False

    async def send(self, value):
        if self.closed:
            raise RuntimeError("stream closed")
        await self._send(
            {"type": "http.response.body", "body": value, "more_body": True}
        )

    async def finish(self):
        if not self.closed:
            self.closed = True
            await self._send(
                {"type": "http.response.body", "body": b"", "more_body": False}
            )
