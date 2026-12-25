"""RFC 4648 Base64 with independent carry buffers and strict final padding."""

from base64 import b64encode, b64decode
from tigrbl_codec_base import StreamCodec, Transform, _nonempty

KIND = "base64"


def _open(encoding):
    pending = bytearray()
    width = 3 if encoding else 4
    ended = False

    def push(data):
        nonlocal ended
        if ended and data:
            raise ValueError("data follows Base64 padding")
        pending.extend(data)
        count = len(pending) // width * width
        chunk = bytes(pending[:count])
        del pending[:count]
        if encoding:
            return _nonempty(b64encode(chunk))
        ended = ended or b"=" in chunk
        if ended and pending:
            raise ValueError("data follows Base64 padding")
        return _nonempty(b64decode(chunk, validate=True))

    def finish():
        if pending and not encoding:
            raise ValueError("incomplete Base64 quartet")
        return _nonempty(b64encode(pending))

    return Transform(push, finish)


def link_stream(spec):
    return StreamCodec(lambda: _open(True), lambda: _open(False))
