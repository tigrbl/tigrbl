"""Incremental gzip, one member per stream and a bounded decoded size."""

import zlib
from tigrbl_codec_base import StreamCodec, Transform, _nonempty

KIND = "gzip"


def link_stream(spec):
    def encoder():
        obj = zlib.compressobj(spec.level, wbits=31)
        return Transform(
            lambda data: _nonempty(obj.compress(data)),
            lambda: _nonempty(obj.flush()),
            lambda: _nonempty(obj.flush(zlib.Z_SYNC_FLUSH)),
        )

    def decoder():
        obj = zlib.decompressobj(wbits=31)
        remaining = spec.max_output_bytes

        def push(data):
            nonlocal remaining
            output = obj.decompress(data, remaining + 1)
            remaining -= len(output)
            if remaining < 0 or obj.unconsumed_tail or obj.unused_data:
                raise ValueError("oversized or trailing gzip data")
            return _nonempty(output)

        def finish():
            if not obj.eof:
                raise ValueError("truncated gzip member")
            return ()

        return Transform(push, finish)

    return StreamCodec(encoder, decoder)
