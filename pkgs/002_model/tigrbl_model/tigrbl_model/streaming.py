"""Transport-independent stream values. Timestamps are integer ticks."""

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class StreamDescriptor:
    stream_id: str
    content_type: str
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class StreamChunk:
    stream_id: str
    payload: bytes
    sequence: int


@dataclass(frozen=True, slots=True)
class StreamEvent:
    stream_id: str
    kind: str
    value: object = None


@dataclass(frozen=True, slots=True)
class StreamCheckpoint:
    stream_id: str
    offset: int
    generation: int = 0


@dataclass(frozen=True, slots=True)
class MediaTimestamp:
    ticks: int
    time_base: Fraction

    def __post_init__(self):
        if self.time_base <= 0:
            raise ValueError("invalid media time base")

    @property
    def seconds(self):
        return self.ticks * self.time_base


@dataclass(frozen=True, slots=True)
class MediaSample:
    track_id: str
    pts: MediaTimestamp
    payload: bytes
    duration: int | None = None


@dataclass(frozen=True, slots=True)
class EncodedMediaPacket(MediaSample):
    dts: int | None = None
    keyframe: bool = False
    configuration: bytes = b""


@dataclass(frozen=True, slots=True)
class AudioFrame(MediaSample):
    sample_rate: int = 48000
    channels: int = 2
    sample_format: str = "s16"


@dataclass(frozen=True, slots=True)
class VideoFrame(MediaSample):
    width: int = 1280
    height: int = 720
    pixel_format: str = "yuv420p"


@dataclass(frozen=True, slots=True)
class MediaTrack:
    descriptor: StreamDescriptor
    codec: str
    time_base: Fraction


@dataclass(frozen=True, slots=True)
class MediaStream:
    tracks: tuple[MediaTrack, ...]


@dataclass(frozen=True, slots=True)
class MediaSegment(StreamChunk):
    initialization: bool = False
    discontinuity: bool = False
