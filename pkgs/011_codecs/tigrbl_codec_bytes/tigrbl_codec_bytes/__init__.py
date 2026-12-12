from typing import Any

_BYTES_TYPES = (bytes, bytearray, memoryview)


def _as_bytes(raw: Any, framing: str) -> bytes:
    if isinstance(raw, _BYTES_TYPES):
        return bytes(raw)
    raise ValueError(f"invalid {framing} framing payload")


def link(spec):
    def raw(value):
        return _as_bytes(value, "bytes")

    return raw, raw
