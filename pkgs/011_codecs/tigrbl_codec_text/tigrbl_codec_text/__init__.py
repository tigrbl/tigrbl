from typing import Any

import codecs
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
