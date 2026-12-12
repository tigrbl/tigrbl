"""Build invocation-local state for a decoded JSON-RPC item."""

from collections.abc import Mapping
from typing import Any
from tigrbl_protocols import (
    error_response as error_response,
    result_response as result_response,
    validate_jsonrpc,
    prepare_jsonrpc,
)

from tigrbl_atoms.atoms.ingress.identity import invocation_identity


def _ctx_get(ctx: Any, key: str, default: Any = None) -> Any:
    getter = getattr(ctx, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except Exception:
            pass
    return getattr(ctx, key, default)


def _session_rpc_context(
    payload: Mapping[str, Any],
    request_id: Any,
    session_ctx: Any,
    message_identity: Mapping[str, Any] | None = None,
    item_index: int | None = None,
) -> dict[str, Any]:
    rpc_ctx: dict[str, Any] = {
        "temp": {"route": {"rpc_envelope": dict(payload)}},
        "jsonrpc": dict(payload),
        "jsonrpc_request_id": request_id,
    }
    if message_identity is not None:
        identity = dict(message_identity)
        if "id" in payload:
            identity["rpc_id"] = request_id
        if item_index is not None:
            identity.pop("attempt_id", None)
            identity = invocation_identity(identity)
            identity["rpc_item_index"] = item_index
        rpc_ctx["identity"] = identity
        rpc_ctx["correlation_id"] = identity["correlation_id"]
    if session_ctx is None:
        return rpc_ctx
    app = _ctx_get(session_ctx, "app")
    if app is not None:
        rpc_ctx["app"] = app
    request = _ctx_get(session_ctx, "request")
    if request is not None:
        rpc_ctx["request"] = request
    temp = _ctx_get(session_ctx, "temp", {})
    if isinstance(temp, Mapping):
        realtime = temp.get("realtime")
        websocket = temp.get("websocket")
        if isinstance(realtime, Mapping):
            rpc_ctx["realtime"] = realtime
        if isinstance(websocket, Mapping):
            rpc_ctx["websocket"] = websocket
    channel = _ctx_get(session_ctx, "channel")
    if channel is not None:
        rpc_ctx["channel"] = channel
    return rpc_ctx


def decode_envelope(value):
    return validate_jsonrpc(value)


def encode_envelope(value):
    return prepare_jsonrpc(value)


for action, name in (
    (decode_envelope, "protocol.decode"),
    (encode_envelope, "protocol.encode"),
):
    action.__tigrbl_atom_name__ = name
    action.__tigrbl_label = "atom:" + name
