"""Build invocation-local state for a decoded application message."""

from collections.abc import Mapping
from typing import Any
from ..ingress.envelopes import JSONRPC, JSON_RECORD
from tigrbl_typing.status.exceptions import HTTPException
from tigrbl_typing.status.converters import http_exc_to_rpc
from tigrbl_atoms.atoms.ingress.identity import invocation_identity


def _ctx_get(ctx: Any, key: str, default: Any = None) -> Any:
    getter = getattr(ctx, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except Exception:
            pass
    return getattr(ctx, key, default)


def session_error(frame, exc, payload):
    if frame is JSONRPC:
        code, message, data = http_exc_to_rpc(exc)
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return frame.error(error, frame.correlation(payload))
    return frame.failure("internal", payload)


def session_context(
    frame,
    payload: Any,
    request_id: Any,
    session_ctx: Any,
    message_identity: Mapping[str, Any] | None = None,
    item_index: int | None = None,
    *,
    reply_required: bool | None = None,
) -> dict[str, Any]:
    temp = {"application_frame": frame}
    context = {"temp": temp}
    if frame is JSONRPC:
        # Maintain existing public hook projections for the compatibility preset.
        temp["route"] = {"rpc_envelope": dict(payload)}
        context["jsonrpc"] = dict(payload)
        context["jsonrpc_request_id"] = request_id
    else:
        context["frame_value"] = payload
    if message_identity is not None:
        identity = (
            dict(message_identity)
            if item_index is None
            else invocation_identity(message_identity, new_attempt=True)
        )
        if reply_required is None:
            reply_required = frame.expects_reply(payload)
        if reply_required:
            identity["rpc_id" if frame is JSONRPC else "frame_id"] = request_id
        if item_index is not None:
            identity["rpc_item_index" if frame is JSONRPC else "item_index"] = (
                item_index
            )
        context["identity"] = identity
        context["correlation_id"] = identity["correlation_id"]
    if session_ctx is None:
        return context
    app = _ctx_get(session_ctx, "app")
    if app is not None:
        context["app"] = app
    request = _ctx_get(session_ctx, "request")
    if request is not None:
        context["request"] = request
    temp = _ctx_get(session_ctx, "temp", {})
    if isinstance(temp, Mapping):
        realtime = temp.get("realtime")
        websocket = temp.get("websocket")
        if isinstance(realtime, Mapping):
            context["realtime"] = realtime
        if isinstance(websocket, Mapping):
            context["websocket"] = websocket
    channel = _ctx_get(session_ctx, "channel")
    if channel is not None:
        context["channel"] = channel
    return context


def staged_error(temp, frame):
    return temp.get("frame_error", temp.get("rpc_error") if frame is JSONRPC else None)


def unwrap_standalone(result):
    # Packed operation dispatch can return the encoded HTTP-style transport
    # response. Unwrap that response before serializing the WebSocket reply.
    if (
        isinstance(result, Mapping)
        and isinstance(result.get("body"), bytes)
        and isinstance(result.get("status_code"), int)
        and "body_iterator" in result
        and "path" in result
        and result["body_iterator"] is None
        and result["path"] is None
    ):
        body = JSON_RECORD.codec.decode(result["body"]) if result["body"] else None
        if result["status_code"] >= 400:
            raise HTTPException(status_code=result["status_code"], detail=body)
        result = body
    return result
