from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tigrbl_codecs.legacy import _as_bytes, _as_text, _dumps, _loads
from tigrbl_core._spec.binding_spec import (
    framing_kind,
    framing_spec_from_kind,
    validate_webtransport_inner_framing,
)
from tigrbl_core._spec.framing import MULTIPART_SPEC_BY_KIND
from tigrbl_framing import (
    link_framing,
    decode_ndjson as _decode_ndjson,
    encode_ndjson as _encode_ndjson,
    encode_sse as _encode_sse,
)
from tigrbl_framing import decode_multipart as _decode_multipart_form_data
from tigrbl_framing import encode_multipart as _encode_multipart_form_data
from tigrbl_protocols import prepare_jsonrpc as _prepare_jsonrpc_payload
from tigrbl_protocols import validate_jsonrpc as _validate_jsonrpc_payload

_WEBSOCKET_FRAME_TYPES = {"websocket.receive", "websocket.send"}


@dataclass(frozen=True)
class FrameCodec:
    name: str
    encode: Any | None
    decode: Any | None

    @property
    def supports_encode(self) -> bool:
        return self.encode is not None

    @property
    def supports_decode(self) -> bool:
        return self.decode is not None


def _websocket_body(payload: Any, framing: str) -> Any:
    if not isinstance(payload, Mapping):
        return payload
    message_type = payload.get("type")
    if message_type is not None and message_type not in _WEBSOCKET_FRAME_TYPES:
        raise ValueError(f"invalid {framing} framing decode payload")
    if "text" in payload:
        return payload["text"]
    if "bytes" in payload:
        return payload["bytes"]
    raise ValueError(f"invalid {framing} framing decode payload")


def _websocket_text_message(text: str) -> dict[str, Any]:
    return {"type": "websocket.send", "text": text}


def _websocket_bytes_message(payload: bytes) -> dict[str, Any]:
    return {"type": "websocket.send", "bytes": payload}


def _decode_json(payload: Any) -> Any:
    return _loads(payload, "json")


def _decode_jsonrpc(payload: Any) -> Any:
    data = _loads(payload, "jsonrpc")
    return _validate_jsonrpc_payload(data)


def _decode_text(payload: Any) -> str:
    return _as_text(payload, "text")


def _decode_bytes(payload: Any) -> bytes:
    return _as_bytes(payload, "bytes")


def _decode_binary(payload: Any) -> bytes:
    return _as_bytes(payload, "binary")


def _decode_stream(payload: Any) -> bytes:
    return _as_bytes(payload, "stream")


def _decode_websocket_text(payload: Any) -> str:
    return _as_text(_websocket_body(payload, "websocket.text"), "websocket.text")


def _decode_websocket_json(payload: Any) -> Any:
    return _loads(_websocket_body(payload, "websocket.json"), "websocket.json")


def _decode_websocket_jsonrpc(payload: Any) -> Any:
    data = _loads(_websocket_body(payload, "websocket.jsonrpc"), "websocket.jsonrpc")
    return _validate_jsonrpc_payload(data)


def _decode_websocket_ndjson(payload: Any) -> list[Any]:
    return _decode_ndjson(
        _websocket_body(payload, "websocket.ndjson"), "websocket.ndjson"
    )


def _decode_websocket_bytes(payload: Any) -> bytes:
    return _as_bytes(_websocket_body(payload, "websocket.bytes"), "websocket.bytes")


def _decode_websocket_binary(payload: Any) -> bytes:
    return _as_bytes(_websocket_body(payload, "websocket.binary"), "websocket.binary")


def _encode_json(payload: Any) -> bytes:
    return _dumps(payload)


def _encode_jsonrpc(payload: Any) -> bytes:
    return _dumps(_prepare_jsonrpc_payload(payload))


def _encode_text(payload: Any) -> bytes:
    return (
        payload.encode("utf-8")
        if isinstance(payload, str)
        else str(payload).encode("utf-8")
    )


def _encode_bytes(payload: Any) -> bytes:
    return _as_bytes(payload, "bytes")


def _encode_binary(payload: Any) -> bytes:
    return _as_bytes(payload, "binary")


def _encode_stream(payload: Any) -> bytes:
    return _as_bytes(payload, "stream")


def _encode_websocket_text(payload: Any) -> dict[str, Any]:
    text = payload["text"] if isinstance(payload, dict) else str(payload)
    return _websocket_text_message(text)


def _encode_websocket_json(payload: Any) -> dict[str, Any]:
    return _websocket_text_message(_dumps(payload).decode("utf-8"))


def _encode_websocket_jsonrpc(payload: Any) -> dict[str, Any]:
    return _websocket_text_message(
        _dumps(_prepare_jsonrpc_payload(payload)).decode("utf-8")
    )


def _encode_websocket_ndjson(payload: Any) -> dict[str, Any]:
    return _websocket_text_message(_encode_ndjson(payload).decode("utf-8"))


def _encode_websocket_bytes(payload: Any) -> dict[str, Any]:
    return _websocket_bytes_message(_as_bytes(payload, "websocket.bytes"))


def _encode_websocket_binary(payload: Any) -> dict[str, Any]:
    return _websocket_bytes_message(_as_bytes(payload, "websocket.binary"))


FRAME_CODECS: dict[str, FrameCodec] = {
    "json": FrameCodec("json", _encode_json, _decode_json),
    "jsonrpc": FrameCodec("jsonrpc", _encode_jsonrpc, _decode_jsonrpc),
    "ndjson": FrameCodec("ndjson", _encode_ndjson, _decode_ndjson),
    "text": FrameCodec("text", _encode_text, _decode_text),
    "bytes": FrameCodec("bytes", _encode_bytes, _decode_bytes),
    "binary": FrameCodec("binary", _encode_binary, _decode_binary),
    "stream": FrameCodec("stream", _encode_stream, _decode_stream),
    "sse": FrameCodec("sse", _encode_sse, None),
    "multipart/form-data": FrameCodec(
        "multipart/form-data",
        _encode_multipart_form_data,
        _decode_multipart_form_data,
    ),
    "websocket.text": FrameCodec(
        "websocket.text",
        _encode_websocket_text,
        _decode_websocket_text,
    ),
    "websocket.json": FrameCodec(
        "websocket.json",
        _encode_websocket_json,
        _decode_websocket_json,
    ),
    "websocket.jsonrpc": FrameCodec(
        "websocket.jsonrpc",
        _encode_websocket_jsonrpc,
        _decode_websocket_jsonrpc,
    ),
    "websocket.ndjson": FrameCodec(
        "websocket.ndjson",
        _encode_websocket_ndjson,
        _decode_websocket_ndjson,
    ),
    "websocket.bytes": FrameCodec(
        "websocket.bytes",
        _encode_websocket_bytes,
        _decode_websocket_bytes,
    ),
    "websocket.binary": FrameCodec(
        "websocket.binary",
        _encode_websocket_binary,
        _decode_websocket_binary,
    ),
}


for _kind, _spec in MULTIPART_SPEC_BY_KIND.items():
    if _kind not in FRAME_CODECS:
        _provider = link_framing(_spec())
        FRAME_CODECS[_kind] = FrameCodec(_kind, _provider.encode, _provider.decode)


def get_frame_codec(framing: str) -> FrameCodec:
    try:
        return FRAME_CODECS[framing]
    except KeyError as exc:
        raise ValueError(f"unsupported framing kind: {framing}") from exc


def supported_frame_codecs() -> tuple[str, ...]:
    return tuple(FRAME_CODECS)


def decode_frame(framing: str, payload: bytes | bytearray | str | Mapping[str, Any]) -> Any:
    codec = get_frame_codec(framing)
    if codec.decode is None:
        raise ValueError(f"unsupported framing decode kind: {framing}")
    return codec.decode(payload)


def encode_frame(framing: str, payload: Any) -> Any:
    codec = get_frame_codec(framing)
    if codec.encode is None:
        raise ValueError(f"unsupported framing encode kind: {framing}")
    return codec.encode(payload)


def encode_webtransport_inner_frame(
    *,
    lane: str,
    framing: str | None,
    payload: Any,
) -> bytes:
    selected = validate_webtransport_inner_framing(
        lane=lane,
        inner_framing=framing_spec_from_kind(framing),
    )
    selected_kind = framing_kind(selected)
    if not selected_kind:
        return _as_bytes(payload, "webtransport")
    return encode_frame(selected_kind, payload)


def decode_webtransport_inner_frame(
    *,
    lane: str,
    framing: str | None,
    payload: bytes | bytearray | str,
) -> Any:
    selected = validate_webtransport_inner_framing(
        lane=lane,
        inner_framing=framing_spec_from_kind(framing),
    )
    selected_kind = framing_kind(selected)
    if not selected_kind:
        return _as_bytes(payload, "webtransport")
    return decode_frame(selected_kind, payload)


__all__ = [
    "decode_frame",
    "decode_webtransport_inner_frame",
    "encode_frame",
    "encode_webtransport_inner_frame",
    "FrameCodec",
    "FRAME_CODECS",
    "get_frame_codec",
    "supported_frame_codecs",
]
