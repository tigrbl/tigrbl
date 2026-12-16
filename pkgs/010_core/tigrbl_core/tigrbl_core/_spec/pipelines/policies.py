"""Portable stream configuration. Instances and provider handles live above core."""

from dataclasses import dataclass
from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class ContainerSpec(SerdeMixin):
    kind: str
    max_bytes: int = 3 * 1024 * 1024

    tracks: tuple = ()

    def __post_init__(self):
        if not self.kind or self.max_bytes <= 0:
            raise ValueError("invalid container")
        if self.tracks:
            from .media import MediaTrackSpec

            if any(
                not isinstance(track, MediaTrackSpec) for track in self.tracks
            ) or len({t.track_id for t in self.tracks}) != len(self.tracks):
                raise ValueError("expected unique media tracks")
            if self.kind in ("tar", "zip", "parquet"):
                raise ValueError("container does not support tracks")


@dataclass(frozen=True, slots=True)
class BufferSpec(SerdeMixin):
    kind: str = "ring"
    max_records: int = 128
    max_bytes: int = 2 * 1024 * 1024
    max_age_ms: int | None = None
    overflow: str = "default"

    def __post_init__(self):
        if (
            self.kind not in ("fifo", "ring")
            or min(self.max_bytes, self.max_records) <= 0
        ):
            raise ValueError("invalid buffer")
        if self.overflow not in ("default", "reject", "evict") or (
            self.kind == "fifo" and self.overflow == "evict"
        ):
            raise ValueError("invalid overflow policy")
        if self.max_age_ms is not None and (
            self.kind == "fifo" or self.max_age_ms <= 0
        ):
            raise ValueError("age eviction requires a ring and a positive duration")
