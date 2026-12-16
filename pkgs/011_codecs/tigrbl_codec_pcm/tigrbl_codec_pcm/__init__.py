"""Interleaved signed PCM. One input tuple per sample frame."""

from struct import Struct
from tigrbl_codec_base import StreamCodec, Transform

KIND = "pcm"


def link_stream(spec):
    try:
        order = {"little": "<", "big": ">"}[spec.byte_order]
        code = {"s8": "b", "s16": "h", "s32": "i"}[spec.format.sample_format]
    except KeyError as exc:
        raise ValueError("unsupported PCM format") from exc
    frame = Struct(order + code * spec.format.channels)

    def decoder():
        pending = b""

        def push(data):
            nonlocal pending
            data = pending + data
            end = len(data) // frame.size * frame.size
            pending = data[end:]
            return tuple(frame.iter_unpack(data[:end]))

        def finish():
            if pending:
                raise ValueError("truncated PCM frame")
            return ()

        return Transform(push, finish)

    return StreamCodec(
        lambda: Transform(lambda samples: (frame.pack(*samples),)), decoder, "samples"
    )
