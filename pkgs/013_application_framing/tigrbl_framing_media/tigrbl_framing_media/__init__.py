"""TPM1 media application envelope. Record boundaries are linked separately."""

from dataclasses import dataclass
from struct import Struct

from tigrbl_core._spec.framing import (
    ApplicationFrameCapabilities,
    ApplicationFramingSpec,
    StructuredFraming,
)

KIND = "media"
CAPABILITIES = ApplicationFrameCapabilities(KIND, supported_codecs=("bytes",))
MEDIA_MAGIC = b"TPM1"
MEDIA_HEADER = Struct("!4sBHIQI")
MEDIA_FLAG_KEYFRAME = 1
MEDIA_FLAG_INITIALIZATION = 2
MEDIA_FLAG_DISCONTINUITY = 4


@dataclass(frozen=True, slots=True)
class MediaFrame:
    track_id: str
    sequence: int
    timestamp_us: int
    payload: bytes
    keyframe: bool = False
    initialization: bool = False
    discontinuity: bool = False


@dataclass(frozen=True, slots=True)
class MediaFramingSpec(ApplicationFramingSpec):
    kind: str = KIND
    max_payload: int = 3 * 1024 * 1024

    def __post_init__(self):
        if self.kind != KIND or not 0 < self.max_payload <= 0xFFFFFFFF:
            raise ValueError("invalid media configuration")

    def total_size(self, header):
        magic, flags, length, _, _, size = MEDIA_HEADER.unpack(header)
        if magic != MEDIA_MAGIC or flags & ~7:
            raise ValueError("invalid media record header")
        if not length:
            raise ValueError("media record requires a track id")
        if size > self.max_payload:
            raise ValueError("media payload exceeds maximum size")
        return MEDIA_HEADER.size + length + size


def link(spec):
    def encode(frame):
        track = frame.track_id.encode()
        if not 0 < len(track) <= 65535:
            raise ValueError("invalid track id")
        if len(frame.payload) > spec.max_payload:
            raise ValueError("media payload exceeds maximum size")
        if not 0 <= frame.sequence < 2**32 or not 0 <= frame.timestamp_us < 2**64:
            raise ValueError("invalid media sequence or time")
        flags = (
            int(frame.keyframe)
            | int(frame.initialization) << 1
            | int(frame.discontinuity) << 2
        )
        return (
            MEDIA_HEADER.pack(
                MEDIA_MAGIC,
                flags,
                len(track),
                frame.sequence,
                frame.timestamp_us,
                len(frame.payload),
            )
            + track
            + frame.payload
        )

    def decode(data):
        if len(data) < MEDIA_HEADER.size or spec.total_size(
            data[: MEDIA_HEADER.size]
        ) != len(data):
            raise ValueError("invalid media record size")
        _, flags, length, sequence, timestamp, _ = MEDIA_HEADER.unpack_from(data)
        end = MEDIA_HEADER.size + length
        return MediaFrame(
            data[MEDIA_HEADER.size : end].decode(),
            sequence,
            timestamp,
            data[end:],
            bool(flags & 1),
            bool(flags & 2),
            bool(flags & 4),
        )

    return StructuredFraming(CAPABILITIES, encode, decode)
