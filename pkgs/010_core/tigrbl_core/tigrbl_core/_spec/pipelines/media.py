"""Audio, video and track configuration independent of codec libraries."""

from dataclasses import dataclass
from ..serde import SerdeMixin
from ..serialization import CodecSpec


@dataclass(frozen=True, slots=True)
class AudioFormatSpec(SerdeMixin):
    sample_rate: int = 48000
    channels: int = 2
    sample_format: str = "s16"

    def __post_init__(self):
        if (
            not self.sample_format
            or self.sample_rate <= 0
            or self.channels not in (1, 2)
        ):
            raise ValueError("expected mono or stereo and a positive sample rate")


@dataclass(frozen=True, slots=True)
class VideoFormatSpec(SerdeMixin):
    width: int = 1280
    height: int = 720
    frame_rate: int = 30
    pixel_format: str = "yuv420p"

    def __post_init__(self):
        if not self.pixel_format or min(self.width, self.height, self.frame_rate) <= 0:
            raise ValueError("invalid video format")


@dataclass(frozen=True, slots=True)
class MediaTrackSpec(SerdeMixin):
    track_id: str
    codec: CodecSpec
    format: AudioFormatSpec | VideoFormatSpec

    def __post_init__(self):
        if not self.track_id or not isinstance(self.codec, CodecSpec):
            raise ValueError("invalid track descriptor")
        if (
            not isinstance(self.format, (AudioFormatSpec, VideoFormatSpec))
            or getattr(self.codec, "format", self.format) != self.format
        ):
            raise ValueError("track format mismatch")


@dataclass(frozen=True, slots=True)
class AudioCodecSpec(CodecSpec):
    format: AudioFormatSpec = AudioFormatSpec()
    bitrate: int = 128000
    extradata: bytes = b""

    def __post_init__(self):
        if (
            not self.kind
            or not isinstance(self.format, AudioFormatSpec)
            or self.bitrate <= 0
        ):
            raise ValueError("invalid audio settings")


@dataclass(frozen=True, slots=True)
class VideoCodecSpec(CodecSpec):
    format: VideoFormatSpec = VideoFormatSpec()
    bitrate: int = 2500000
    keyframe_interval: int = 60
    low_latency: bool = True
    extradata: bytes = b""

    def __post_init__(self):
        if (
            not self.kind
            or not isinstance(self.format, VideoFormatSpec)
            or min(self.bitrate, self.keyframe_interval) <= 0
        ):
            raise ValueError("invalid video settings")
