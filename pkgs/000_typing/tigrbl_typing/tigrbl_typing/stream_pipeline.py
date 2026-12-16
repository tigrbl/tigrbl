"""Structural contract shared by incremental transforms."""

from typing import Protocol, Any


class StreamTransform(Protocol):
    def feed(self, value: Any) -> tuple[Any, ...]: ...
    def flush(self) -> tuple[Any, ...]: ...
    def finish(self) -> tuple[Any, ...]: ...
    def abort(self) -> None: ...


class Encoder(StreamTransform, Protocol):
    """An encoding direction owns its own state."""


class Decoder(StreamTransform, Protocol):
    """A decoding direction owns its own state."""


class StatefulCodec(Protocol):
    def encoder(self) -> Encoder: ...
    def decoder(self) -> Decoder: ...


class Muxer(Protocol):
    def feed(self, stream_id: str, value: Any) -> tuple[bytes, ...]: ...
    def finish_stream(self, stream_id: str) -> None: ...
    def finish(self) -> tuple[bytes, ...]: ...
    def abort(self) -> None: ...


class Demuxer(StreamTransform, Protocol):
    """Emits stream id and value pairs."""


class BufferCursor(Protocol):
    offset: int
    dropped: int
    discontinuity: bool


class Buffer(Protocol):
    def append(self, value: Any, *, size: int) -> Any: ...


class StreamPipeline(Protocol):
    def reader(self) -> Any: ...
    def writer(self) -> Any: ...


class StreamFactory(Protocol):
    def open(self) -> Any: ...


class Fragmenter(Protocol):
    def split(self, message_id: int, data: bytes) -> tuple[bytes, ...]: ...


class Reassembler(Protocol):
    def feed(self, fragment: bytes) -> bytes | None: ...
    def abort(self) -> None: ...
