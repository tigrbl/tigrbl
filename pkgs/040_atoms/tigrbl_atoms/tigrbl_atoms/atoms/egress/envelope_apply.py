from __future__ import annotations

from tigrbl_protocols import error_envelope, result_response

from ...types import Atom, Ctx, EncodedCtx
from ...stages import Encoded

from typing import Any, MutableMapping

from ... import events as _ev
from .._temp import _ensure_temp

ANCHOR = _ev.EGRESS_ENVELOPE_APPLY


def _is_jsonrpc(ctx: Any, egress: MutableMapping[str, Any]) -> bool:
    route = getattr(ctx, "gw_raw", None)
    if getattr(route, "kind", None) == "jsonrpc":
        return True

    path = getattr(route, "path", None)
    app = getattr(ctx, "app", None)
    prefix = getattr(app, "jsonrpc_prefix", None)
    if isinstance(path, str) and isinstance(prefix, str):
        if (path.rstrip("/") or "/") == (prefix.rstrip("/") or "/"):
            return True

    explicit = egress.get("response_kind")
    if explicit == "jsonrpc":
        return True

    raw = getattr(ctx, "raw", None)
    scope = getattr(raw, "scope", None)
    path = scope.get("path") if isinstance(scope, dict) else None
    if isinstance(prefix, str) and isinstance(path, str):
        norm_prefix = prefix.rstrip("/") or "/"
        norm_path = path.rstrip("/") or "/"
        if norm_path == norm_prefix:
            return True

    return False


def publish_rpc(ctx, egress, envelope, payload, error=None):
    """Use an explicit gateway request ID before the projected frame ID."""
    request = getattr(getattr(ctx, "gw_raw", None), "rpc", None)
    if not isinstance(request, dict):
        request = envelope
    rpc_id = request.get("id") if isinstance(request, dict) else None
    egress["enveloped"] = (
        error_envelope(error, rpc_id)
        if isinstance(error, dict)
        else result_response(payload, rpc_id)
    )


def _run(obj: object | None, ctx: Any) -> None:
    del obj
    temp = _ensure_temp(ctx)
    egress = temp.setdefault("egress", {})

    payload = egress.get("wire_payload")
    if payload is None and "result" in egress:
        payload = egress.get("result")
    if payload is None and hasattr(ctx, "result"):
        payload = getattr(ctx, "result", None)
    temp = getattr(ctx, "temp", None)
    rpc_error = temp.get("rpc_error") if isinstance(temp, dict) else None
    if payload is None and not isinstance(rpc_error, dict):
        return

    route = temp.get("route") if isinstance(temp, dict) else None
    maybe_env = route.get("rpc_envelope") if isinstance(route, dict) else None
    if (
        isinstance(maybe_env, dict) and maybe_env.get("jsonrpc") == "2.0"
    ) or _is_jsonrpc(ctx, egress):
        publish_rpc(ctx, egress, maybe_env, payload, rpc_error)
        return

    envelope = egress.get("envelope")
    if isinstance(envelope, dict):
        data = dict(envelope)
        data.setdefault("data", payload)
        egress["enveloped"] = data
    else:
        egress["enveloped"] = payload


class AtomImpl(Atom[Encoded, Encoded, Exception]):
    name = "egress.envelope_apply"
    anchor = ANCHOR

    async def __call__(self, obj: object | None, ctx: Ctx[Encoded]) -> Ctx[Encoded]:
        _run(obj, ctx)
        return ctx.promote(EncodedCtx)


INSTANCE = AtomImpl()

__all__ = ["ANCHOR", "INSTANCE"]
