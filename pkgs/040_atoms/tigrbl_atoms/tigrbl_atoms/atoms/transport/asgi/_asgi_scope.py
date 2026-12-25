from __future__ import annotations

from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type

from typing import Any, Mapping
from urllib.parse import parse_qs

from tigrbl_atoms.atoms.session.channel_taxonomy import (
    channel_family as _channel_family,
    channel_kind as _channel_kind,
    channel_subevents as _subevents,
    normalize_exchange,
)
from tigrbl_typing.channel import OpChannel


def _headers(scope: Mapping[str, Any]) -> dict[str, str]:
    pairs = scope.get("headers", ())
    out: dict[str, str] = {}
    for key, value in pairs or ():
        try:
            out[bytes(key).decode("latin-1").lower()] = bytes(value).decode("latin-1")
        except Exception:
            continue
    return out


def _query(scope: Mapping[str, Any]) -> dict[str, list[str]]:
    raw = scope.get("query_string", b"")
    if not raw:
        return {}
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not isinstance(raw, (bytes, bytearray)):
        return {}
    return {
        key: [str(item) for item in values]
        for key, values in parse_qs(
            bytes(raw).decode("utf-8"), keep_blank_values=True
        ).items()
    }


def _scheme(scope: Mapping[str, Any]) -> str:
    return str(scope.get("scheme") or "").lower()


_HTTP_EXCHANGE = (
    _channel_kind("http", "request_response"),
    _channel_family("http", "request_response"),
    _subevents("http", "request_response"),
)


def build_asgi_channel(
    env: Any,
    *,
    exchange: str = "request_response",
    protocol: str | None = None,
    framing: str | None = None,
    scope_type: str | None = None,
) -> OpChannel:
    if exchange != "request_response":
        exchange = normalize_exchange(exchange)
    scope = getattr(env, "scope", {}) or {}
    if scope_type is None:
        scope_type = projected_scope_type(scope, "http")
    path = str(scope.get("path") or "/")
    method = scope.get("method")
    protocol_name = protocol or _scheme(scope) or scope_type
    selector = path
    if scope_type == "http" and isinstance(method, str):
        selector = f"{method.upper()} {path}"
    if scope_type == "http" and exchange == "request_response":
        kind, family, subevents = _HTTP_EXCHANGE
    else:
        kind = _channel_kind(scope_type, exchange)
        family = _channel_family(scope_type, exchange)
        subevents = _subevents(scope_type, exchange)
    return OpChannel(
        kind=kind,
        family=family,
        exchange=exchange,
        protocol=protocol_name,
        path=path,
        method=str(method).upper() if isinstance(method, str) else None,
        selector=selector,
        framing=framing,
        subevents=subevents,
        headers=_headers(scope),
        query=_query(scope),
        path_params=scope.get("path_params", {}) or {},
        send=getattr(env, "send", None),
        receive=getattr(env, "receive", None),
    )
