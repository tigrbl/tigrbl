from typing import Any

import codecs
from tigrbl_codec_base import StreamCodec, Transform, _nonempty
from tigrbl_codec_bytes import _BYTES_TYPES


def _as_text(raw: Any, framing: str) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, _BYTES_TYPES):
        try:
            return bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"invalid {framing} framing decode payload") from exc
    raise ValueError(f"invalid {framing} framing decode payload")


def link(spec):
    encoding = codecs.lookup(spec.encoding).name
    return (lambda v: v.encode(encoding), lambda b: b.decode(encoding))


def _incremental(factory, method, empty):
    step = getattr(factory(), method)
    return Transform(
        lambda value: _nonempty(step(value)), lambda: _nonempty(step(empty, final=True))
    )


def link_stream(spec):
    enc = codecs.getincrementalencoder(spec.encoding)
    dec = codecs.getincrementaldecoder(spec.encoding)
    return StreamCodec(
        lambda: _incremental(enc, "encode", ""),
        lambda: _incremental(dec, "decode", b""),
        input_type="text",
    )
