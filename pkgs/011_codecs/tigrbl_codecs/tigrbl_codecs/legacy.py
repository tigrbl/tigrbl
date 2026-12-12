from __future__ import annotations

import json
from typing import Any

_BYTES_TYPES = (bytes, bytearray, memoryview)


def _loads(raw: bytes | bytearray | str, framing: str) -> Any:
    try:
        text = _as_text(raw, framing)
        return json.loads(text)
    except Exception as exc:
        raise ValueError(f"invalid {framing} framing decode payload") from exc


def _dumps(payload: Any) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _as_text(raw: Any, framing: str) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, _BYTES_TYPES):
        try:
            return bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"invalid {framing} framing decode payload") from exc
    raise ValueError(f"invalid {framing} framing decode payload")


def _as_bytes(raw: Any, framing: str) -> bytes:
    if isinstance(raw, _BYTES_TYPES):
        return bytes(raw)
    raise ValueError(f"invalid {framing} framing payload")
