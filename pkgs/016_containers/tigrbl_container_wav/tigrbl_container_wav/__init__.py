"""Single-track PCM WAV. Samples are interleaved signed little-endian bytes."""

import wave
from tigrbl_container_base import ContainerCapabilities, FileSession

KIND = "wav"
CAPABILITIES = ContainerCapabilities(KIND, True, True)


def link(spec):
    if len(spec.tracks) != 1:
        raise ValueError("WAV requires a single PCM track")
    track = spec.tracks[0]
    fmt = track.format
    if (
        track.codec.kind != "pcm"
        or track.codec.byte_order != "little"
        or fmt.sample_format not in ("s16", "s32")
    ):
        raise ValueError("WAV supports signed 16/32-bit little-endian PCM")
    width = int(fmt.sample_format[1:]) // 8
    size = fmt.channels * width

    class WavSession(FileSession):
        def __init__(self, encode):
            super().__init__(spec, encode)
            if encode:
                self.writer = wave.open(self.data, "wb")
                self.writer.setparams(
                    (fmt.channels, width, fmt.sample_rate, 0, "NONE", "not compressed")
                )

        def add(self, value):
            if len(value) % size:
                raise ValueError("partial sample frame")
            self.writer.writeframesraw(value)

        def seal(self):
            self.writer.close()

        def abort(self):
            if self.encode:
                self.writer.close()
            super().abort()

        def read(self):
            with wave.open(self.data, "rb") as reader:
                if (
                    reader.getparams()[:3] != (fmt.channels, width, fmt.sample_rate)
                    or reader.getnframes() * size > spec.max_bytes
                ):
                    raise ValueError("unexpected WAV format or size")
                data = reader.readframes(reader.getnframes())
                if len(data) != reader.getnframes() * size:
                    raise ValueError("truncated WAV")
                yield data

    return WavSession
