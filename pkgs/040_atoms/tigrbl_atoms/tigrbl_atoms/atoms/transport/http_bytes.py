"""Demand-driven ASGI input. No background pump or queue."""

from .byte_stream import ByteStream


class HttpBytes(ByteStream):
    def __init__(self, receive, policy):
        super().__init__(policy)
        self._receive = receive
        self._reading = False

    async def receive(self):
        if self.cancelled:
            raise ConnectionError("upload cancelled")
        if self._reading:
            raise RuntimeError("concurrent request reads")
        self._reading = True
        try:
            while not self.finished:
                message = await self._receive()
                if message["type"] != "http.request":
                    self.cancelled = True
                    raise ConnectionError("request ended before body completion")
                chunk = self.account(message.get("body", b""))
                self.finished = not message.get("more_body", False)
                if chunk:
                    return chunk
            raise StopAsyncIteration
        finally:
            self._reading = False
