"""Session-local stream operations. Physical stream I/O belongs to the carrier."""

from dataclasses import dataclass, field
from time import monotonic
from typing import Callable, Protocol

from tigrbl_core._spec import OpSpec


class Reader(Protocol):
    def feed(self, data: bytes, *, final: bool = False) -> list: ...


@dataclass
class StreamReader:
    """Retire a protocol-specific reader on FIN, cancellation or decoding failure."""

    reader: Reader
    closed: bool = field(default=False, init=False)

    def feed(self, data, *, final=False):
        if self.closed:
            raise ValueError("stream closed")
        try:
            records = self.reader.feed(data, final=final)
        except Exception:
            self.close()
            raise
        if final:
            self.close()
        return records

    def close(self):
        if not self.closed:
            self.closed = True
            abort = getattr(self.reader, "abort", None)
            if abort is not None:
                abort()


class StreamOperations:
    """Adapt a session's factory registry. Call only from trusted application code."""

    def __init__(self, factories, *, clock: Callable[[], float] = monotonic):
        self.factories = factories
        self.clock = clock

    def reserve(self, request_id, role, instance, *, initiator):
        return self.factories.reserve(
            request_id, role, instance, initiator=initiator, now=self.clock()
        )

    def attach(self, request_id, stream_id):
        self.factories.attach(request_id, stream_id, now=self.clock())

    def cancel(self, request_id):
        self.factories.cancel(request_id)

    def expire(self):
        return self.factories.expire(self.clock())

    def release(self, stream_id):
        self.factories.release(stream_id)

    async def receive(self, stream_id, data, *, role, dispatch, final=False):
        """Check the stream role before consuming bytes or invoking a handler."""
        if self.factories.active[stream_id][0].role != role:
            raise ValueError(f"expected {role} stream")
        try:
            return [
                await dispatch(record)
                for record in self.feed(stream_id, data, final=final)
            ]
        except Exception:
            self.release(stream_id)
            raise

    def feed(self, stream_id, data, *, final=False):
        try:
            return self.factories.feed(stream_id, data, final=final)
        finally:
            if final:
                self.release(stream_id)


def operation(name, *, hooks=()):
    """Resolve state per call so a reusable operation never captures a session."""
    methods = {
        key: getattr(StreamOperations, key)
        for key in ("reserve", "attach", "cancel", "expire", "release", "feed")
    }
    method = methods[name]

    async def handle(ctx):
        streams = StreamOperations(ctx["scope"]["state"]["tigrbl.factories"])
        return method(streams, **ctx["payload"])

    return OpSpec(
        alias=f"stream_{name}",
        target="custom",
        handler=handle,
        hooks=tuple(hooks),
        persist="skip",
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
    )
