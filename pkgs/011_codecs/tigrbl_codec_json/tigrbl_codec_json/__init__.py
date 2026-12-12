from typing import Any

import json
from tigrbl_codec_text import _as_text


def _loads(raw: bytes | bytearray | str, framing: str) -> Any:
    try:
        text = _as_text(raw, framing)
        return json.loads(text)
    except Exception as exc:
        raise ValueError(f"invalid {framing} framing decode payload") from exc


def _dumps(payload: Any) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _invalid_number(value):
    raise ValueError(f"invalid JSON number {value}")


def link(spec):
    def encode(value):
        return json.dumps(
            value,
            ensure_ascii=spec.ensure_ascii,
            allow_nan=False,
            separators=(",", ":") if spec.compact else None,
        ).encode("utf-8")

    def decode(data):
        return json.loads(data.decode("utf-8"), parse_constant=_invalid_number)

    return encode, decode
