"""Resolve local connection paths before router mounting."""

from types import MappingProxyType

DEFAULT_BINDING_PATHS = MappingProxyType(
    {
        "ws": "/ws",
        "wss": "/wss",
        "webtransport": "/wt",
        "http.jsonrpc": "/rpc",
        "https.jsonrpc": "/rpc",
    }
)


def resolve_binding_path(
    proto: str,
    path: str | None = None,
    *,
    router_default: str | None = None,
    app_default: str | None = None,
) -> str:
    value = next(
        (v for v in (path, router_default, app_default) if v is not None), None
    )
    if value is None:
        value = DEFAULT_BINDING_PATHS[proto]
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or value.startswith("//")
        or any(c in value for c in "?#\r\n")
    ):
        raise ValueError(f"invalid binding path {value!r}")
    return value
