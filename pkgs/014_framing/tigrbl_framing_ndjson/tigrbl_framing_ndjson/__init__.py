"""Legacy line-delimited JSON sequences, including WebSocket payloads."""

from collections.abc import Mapping, Iterable
from typing import Any
from tigrbl_codec_json import _dumps, _loads
from tigrbl_codec_text import _as_text
from tigrbl_core._spec.framing import NdjsonFramingSpec
from tigrbl_core._spec.framing import ApplicationFrameCapabilities, StructuredFraming

_BYTES_TYPES = (bytes, bytearray, memoryview)


def decode_ndjson(payload: Any, framing: str = "ndjson") -> list[Any]:
    text = _as_text(payload, framing)
    if text == "":
        return []
    records: list[Any] = []
    for line in text.splitlines():
        if not line.strip():
            raise ValueError(f"invalid {framing} framing decode payload")
        try:
            records.append(_loads(line, framing))
        except Exception as exc:
            raise ValueError(f"invalid {framing} framing decode payload") from exc
    return records


def encode_ndjson(payload: Any) -> bytes:
    if isinstance(payload, Mapping) or isinstance(payload, (str, *_BYTES_TYPES)):
        raise ValueError("invalid ndjson framing payload")
    if not isinstance(payload, Iterable):
        raise ValueError("invalid ndjson framing payload")
    return b"".join(_dumps(record) + b"\n" for record in payload)


CAPABILITIES = ApplicationFrameCapabilities("ndjson", representation="sequence", supports_batch=True)


def link(spec):
    if not isinstance(spec, NdjsonFramingSpec):
        raise TypeError("expected NdjsonFramingSpec")
    return StructuredFraming(CAPABILITIES, encode_ndjson, decode_ndjson)
