from dataclasses import dataclass, field
from ..serialization import CodecSpec
from .policies import ContainerSpec, BufferSpec
from .media import AudioCodecSpec, VideoCodecSpec
from .stages import StreamPipelineSpec


@dataclass(frozen=True, slots=True)
class GzipCodecSpec(CodecSpec):
    kind: str = field(default="gzip", kw_only=True)
    level: int = 6
    max_output_bytes: int = 16 * 1024 * 1024

    def __post_init__(self):
        if (
            self.kind != "gzip"
            or not 0 <= self.level <= 9
            or self.max_output_bytes <= 0
        ):
            raise ValueError("invalid gzip configuration")


@dataclass(frozen=True, slots=True)
class Base64CodecSpec(CodecSpec):
    kind: str = field(default="base64", kw_only=True)

    def __post_init__(self):
        CodecSpec.__post_init__(self)
        if self.kind != "base64":
            raise ValueError("wrong base64 discriminator")


@dataclass(frozen=True, slots=True)
class PcmCodecSpec(AudioCodecSpec):
    kind: str = field(default="pcm", kw_only=True)
    byte_order: str = "little"

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "pcm":
            raise ValueError("wrong pcm discriminator")
        if self.byte_order not in ("little", "big"):
            raise ValueError("invalid PCM byte order")


@dataclass(frozen=True, slots=True)
class OpusCodecSpec(AudioCodecSpec):
    kind: str = field(default="opus", kw_only=True)

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "opus":
            raise ValueError("wrong opus discriminator")


@dataclass(frozen=True, slots=True)
class AacCodecSpec(AudioCodecSpec):
    kind: str = field(default="aac", kw_only=True)

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "aac":
            raise ValueError("wrong aac discriminator")


@dataclass(frozen=True, slots=True)
class FlacCodecSpec(AudioCodecSpec):
    kind: str = field(default="flac", kw_only=True)

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "flac":
            raise ValueError("wrong flac discriminator")


@dataclass(frozen=True, slots=True)
class Mp3CodecSpec(AudioCodecSpec):
    kind: str = field(default="mp3", kw_only=True)

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "mp3":
            raise ValueError("wrong mp3 discriminator")


@dataclass(frozen=True, slots=True)
class VorbisCodecSpec(AudioCodecSpec):
    kind: str = field(default="vorbis", kw_only=True)

    def __post_init__(self):
        AudioCodecSpec.__post_init__(self)
        if self.kind != "vorbis":
            raise ValueError("wrong vorbis discriminator")


@dataclass(frozen=True, slots=True)
class Vp8CodecSpec(VideoCodecSpec):
    kind: str = field(default="vp8", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "vp8":
            raise ValueError("wrong vp8 discriminator")


@dataclass(frozen=True, slots=True)
class Vp9CodecSpec(VideoCodecSpec):
    kind: str = field(default="vp9", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "vp9":
            raise ValueError("wrong vp9 discriminator")


@dataclass(frozen=True, slots=True)
class H264CodecSpec(VideoCodecSpec):
    kind: str = field(default="h264", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "h264":
            raise ValueError("wrong h264 discriminator")


@dataclass(frozen=True, slots=True)
class H265CodecSpec(VideoCodecSpec):
    kind: str = field(default="h265", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "h265":
            raise ValueError("wrong h265 discriminator")


@dataclass(frozen=True, slots=True)
class Av1CodecSpec(VideoCodecSpec):
    kind: str = field(default="av1", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "av1":
            raise ValueError("wrong av1 discriminator")


@dataclass(frozen=True, slots=True)
class MjpegCodecSpec(VideoCodecSpec):
    kind: str = field(default="mjpeg", kw_only=True)

    def __post_init__(self):
        VideoCodecSpec.__post_init__(self)
        if self.kind != "mjpeg":
            raise ValueError("wrong mjpeg discriminator")


@dataclass(frozen=True, slots=True)
class WebMContainerSpec(ContainerSpec):
    kind: str = field(default="webm", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "webm":
            raise ValueError("wrong webm discriminator")


@dataclass(frozen=True, slots=True)
class MatroskaContainerSpec(ContainerSpec):
    kind: str = field(default="matroska", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "matroska":
            raise ValueError("wrong matroska discriminator")


@dataclass(frozen=True, slots=True)
class Mp4ContainerSpec(ContainerSpec):
    kind: str = field(default="mp4", kw_only=True)
    fragmented: bool = False

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "mp4":
            raise ValueError("wrong mp4 discriminator")


@dataclass(frozen=True, slots=True)
class OggContainerSpec(ContainerSpec):
    kind: str = field(default="ogg", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "ogg":
            raise ValueError("wrong ogg discriminator")


@dataclass(frozen=True, slots=True)
class MpegTsContainerSpec(ContainerSpec):
    kind: str = field(default="mpegts", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "mpegts":
            raise ValueError("wrong mpegts discriminator")


@dataclass(frozen=True, slots=True)
class WavContainerSpec(ContainerSpec):
    kind: str = field(default="wav", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "wav":
            raise ValueError("wrong wav discriminator")


@dataclass(frozen=True, slots=True)
class ZipContainerSpec(ContainerSpec):
    kind: str = field(default="zip", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "zip":
            raise ValueError("wrong zip discriminator")


@dataclass(frozen=True, slots=True)
class TarContainerSpec(ContainerSpec):
    kind: str = field(default="tar", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "tar":
            raise ValueError("wrong tar discriminator")


@dataclass(frozen=True, slots=True)
class ParquetContainerSpec(ContainerSpec):
    kind: str = field(default="parquet", kw_only=True)

    def __post_init__(self):
        ContainerSpec.__post_init__(self)
        if self.kind != "parquet":
            raise ValueError("wrong parquet discriminator")


@dataclass(frozen=True, slots=True)
class RingBufferSpec(BufferSpec):
    kind: str = field(default="ring", kw_only=True)

    def __post_init__(self):
        BufferSpec.__post_init__(self)
        if self.kind != "ring":
            raise ValueError("wrong ring discriminator")


@dataclass(frozen=True, slots=True)
class FifoBufferSpec(BufferSpec):
    kind: str = field(default="fifo", kw_only=True)

    def __post_init__(self):
        BufferSpec.__post_init__(self)
        if self.kind != "fifo":
            raise ValueError("wrong fifo discriminator")


def tar_gzip(*, max_bytes=3 * 1024 * 1024):
    return StreamPipelineSpec(
        stages=(
            TarContainerSpec(max_bytes=max_bytes),
            GzipCodecSpec(max_output_bytes=max_bytes),
        )
    )
