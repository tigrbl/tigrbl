from __future__ import annotations

from typing import Any

from .codec import _websocket_body, decode_frame, encode_frame
from .records import deframe, deserialize, frame, serialize
from tigrbl_atoms.atoms.session.jsonrpc import decode_envelope, encode_envelope


def _ctx_get(ctx: Any, key: str, default: Any = None) -> Any:
    getter = getattr(ctx, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except Exception:
            pass
    return getattr(ctx, key, default)


def _ctx_set(ctx: Any, key: str, value: Any) -> None:
    try:
        ctx[key] = value
        return
    except Exception:
        pass
    setattr(ctx, key, value)


def _temp(ctx: Any) -> dict[str, Any]:
    temp = _ctx_get(ctx, "temp")
    if not isinstance(temp, dict):
        temp = {}
        _ctx_set(ctx, "temp", temp)
    return temp


def _ws_state(ctx: Any) -> dict[str, Any]:
    return _temp(ctx).setdefault("websocket", {})


async def decode(ctx: Any, *, record=None) -> Any:
    state = _ws_state(ctx)
    if record is None:
        payload = decode_frame("websocket.jsonrpc", state.get("message"))
    else:
        body = _websocket_body(state.get("message"), "websocket.jsonrpc")
        raw = body.encode("utf-8") if isinstance(body, str) else body
        reader = state.get("_record_reader")
        if reader is None:
            reader = state["_record_reader"] = record.new_framer()
        (data,) = deframe(reader, raw, final=True)
        payload = decode_envelope(deserialize(record.codec, data))
    state["decoded"] = payload
    return payload


async def encode(ctx: Any, *, record=None) -> Any:
    state = _ws_state(ctx)
    if record is None:
        outbound = encode_frame("websocket.jsonrpc", state.get("response"))
    else:
        data = serialize(record.codec, encode_envelope(state["response"]))
        writer = state.get("_record_writer")
        if writer is None:
            writer = state["_record_writer"] = record.new_framer()
        outbound = {
            "type": "websocket.send",
            "text": frame(writer, data).decode("utf-8"),
        }
    state["outbound"] = outbound
    return outbound


setattr(decode, "__tigrbl_atom_name__", "framing.decode")
setattr(decode, "__tigrbl_label", "atom:framing.decode")
setattr(encode, "__tigrbl_atom_name__", "framing.encode")
setattr(encode, "__tigrbl_label", "atom:framing.encode")


__all__ = ["decode", "encode"]
