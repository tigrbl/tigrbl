"""Portable stream configuration. Instances and provider handles live above core."""

from dataclasses import dataclass
from ..serde import SerdeMixin
from ..serialization import CodecSpec


@dataclass(frozen=True, slots=True)
class ContainerSpec(SerdeMixin):
    kind: str
    max_bytes: int = 3 * 1024 * 1024

    def __post_init__(self):
        if not self.kind or self.max_bytes <= 0:
            raise ValueError("invalid container")


@dataclass(frozen=True, slots=True)
class BufferSpec(SerdeMixin):
    kind: str = "ring"
    max_records: int = 128
    max_bytes: int = 2 * 1024 * 1024
    max_age_ms: int | None = None

    def __post_init__(self):
        if (
            self.kind not in ("fifo", "ring")
            or min(self.max_bytes, self.max_records) <= 0
        ):
            raise ValueError("invalid buffer")
        if self.max_age_ms is not None and (
            self.kind == "fifo" or self.max_age_ms <= 0
        ):
            raise ValueError("age eviction requires a ring and a positive duration")


@dataclass(frozen=True, slots=True)
class StreamPipelineSpec(SerdeMixin):
    codec: CodecSpec | None = None
    container: ContainerSpec | None = None
    buffer: BufferSpec | None = None

    def __post_init__(self):
        if self.codec is None and self.container is None and self.buffer is None:
            raise ValueError("empty stream pipeline")
