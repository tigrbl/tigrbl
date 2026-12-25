"""Portable stream configuration."""

from .policies import ContainerSpec as ContainerSpec, BufferSpec as BufferSpec
from .stages import (
    FragmentationSpec as FragmentationSpec,
    StreamStageSpec as StreamStageSpec,
    StreamGraphSpec as StreamGraphSpec,
    StreamPipelineSpec as StreamPipelineSpec,
)

from .media import (
    AudioFormatSpec as AudioFormatSpec,
    VideoFormatSpec as VideoFormatSpec,
    MediaTrackSpec as MediaTrackSpec,
    AudioCodecSpec as AudioCodecSpec,
    VideoCodecSpec as VideoCodecSpec,
)

from .providers import (
    GzipCodecSpec as GzipCodecSpec,
    Base64CodecSpec as Base64CodecSpec,
    PcmCodecSpec as PcmCodecSpec,
    OpusCodecSpec as OpusCodecSpec,
    AacCodecSpec as AacCodecSpec,
    FlacCodecSpec as FlacCodecSpec,
    Mp3CodecSpec as Mp3CodecSpec,
    VorbisCodecSpec as VorbisCodecSpec,
    Vp8CodecSpec as Vp8CodecSpec,
    Vp9CodecSpec as Vp9CodecSpec,
    H264CodecSpec as H264CodecSpec,
    H265CodecSpec as H265CodecSpec,
    Av1CodecSpec as Av1CodecSpec,
    MjpegCodecSpec as MjpegCodecSpec,
    WebMContainerSpec as WebMContainerSpec,
    MatroskaContainerSpec as MatroskaContainerSpec,
    Mp4ContainerSpec as Mp4ContainerSpec,
    OggContainerSpec as OggContainerSpec,
    MpegTsContainerSpec as MpegTsContainerSpec,
    WavContainerSpec as WavContainerSpec,
    ZipContainerSpec as ZipContainerSpec,
    TarContainerSpec as TarContainerSpec,
    ParquetContainerSpec as ParquetContainerSpec,
    RingBufferSpec as RingBufferSpec,
    FifoBufferSpec as FifoBufferSpec,
    tar_gzip as tar_gzip,
)

# Keep the existing portable type identifier across the module split.
StreamPipelineSpec.__module__ = __name__

ContainerSpec.__module__ = __name__
BufferSpec.__module__ = __name__
