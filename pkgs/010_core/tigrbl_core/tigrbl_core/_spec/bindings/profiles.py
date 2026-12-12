from __future__ import annotations

from typing import Literal

from ..framing import (
    MULTIPART_SPEC_BY_KIND,
    FramingSpec,
    JsonFramingSpec,
    JsonRpcFramingSpec,
    SseFramingSpec,
    StreamFramingSpec,
    TextFramingSpec,
    normalize_framing_spec,
)
from .exchange import normalize_exchange

BindingProfile = Literal[
    "rest",
    "jsonrpc",
    "stream",
    "sse",
    "websocket",
    "webtransport",
    "session",
    "bidi_stream",
    "unidi_client_stream",
    "unidi_server_stream",
    "message",
    "datagram",
]

WebTransportLane = Literal[
    "session",
    "bidi_stream",
    "unidi_client_stream",
    "unidi_server_stream",
    "datagram",
]

WebTransportStreamKind = Literal[
    "bidi_stream",
    "unidi_client_stream",
    "unidi_server_stream",
]

APP_LEVEL_FRAMING_SUPPORT: dict[str, tuple[str, ...]] = {
    "http.rest": ("json", *MULTIPART_SPEC_BY_KIND),
    "https.rest": ("json", *MULTIPART_SPEC_BY_KIND),
    "http.jsonrpc": ("jsonrpc",),
    "https.jsonrpc": ("jsonrpc",),
    "http.stream": (
        "stream",
        "bytes",
        "binary",
        "text",
        "json",
        "ndjson",
        "jsonrpc",
    ),
    "https.stream": (
        "stream",
        "bytes",
        "binary",
        "text",
        "json",
        "ndjson",
        "jsonrpc",
    ),
    "http.sse": ("sse",),
    "https.sse": ("sse",),
    "ws": ("text", "bytes", "binary", "json", "jsonrpc", "ndjson"),
    "wss": ("text", "bytes", "binary", "json", "jsonrpc", "ndjson"),
    "webtransport": (),
}

BINDING_PROFILE_EXCHANGE_SUPPORT: dict[str, tuple[str, ...]] = {
    "http.rest": ("request_response",),
    "https.rest": ("request_response",),
    "http.jsonrpc": ("request_response",),
    "https.jsonrpc": ("request_response",),
    "http.stream": ("server_stream", "client_stream"),
    "https.stream": ("server_stream", "client_stream"),
    "http.sse": ("server_stream",),
    "https.sse": ("server_stream",),
    "ws": ("bidirectional_stream",),
    "wss": ("bidirectional_stream",),
    "webtransport": ("bidirectional_stream", "client_stream", "server_stream"),
}

WEBTRANSPORT_NATIVE_LANES: tuple[str, ...] = (
    "session",
    "bidi_stream",
    "unidi_client_stream",
    "unidi_server_stream",
    "datagram",
)

WEBTRANSPORT_INNER_FRAMING_SUPPORT: dict[str, tuple[str, ...]] = {
    "session": (),
    "bidi_stream": ("bytes", "binary", "text", "json", "jsonrpc", "ndjson"),
    "unidi_client_stream": ("bytes", "binary", "text", "json", "jsonrpc", "ndjson"),
    "unidi_server_stream": ("bytes", "binary", "text", "json", "jsonrpc", "ndjson"),
    "datagram": ("bytes", "binary", "text", "json", "jsonrpc"),
}

WEBTRANSPORT_LANE_EXCHANGES: dict[str, str] = {
    "session": "bidirectional_stream",
    "bidi_stream": "bidirectional_stream",
    "unidi_client_stream": "client_stream",
    "unidi_server_stream": "server_stream",
    "datagram": "bidirectional_stream",
}

_PROFILE_DEFAULTS: dict[str, tuple[str, str]] = {
    "rest": ("request_response", "json"),
    "jsonrpc": ("request_response", "jsonrpc"),
    "stream": ("server_stream", "stream"),
    "sse": ("server_stream", "sse"),
    "websocket": ("bidirectional_stream", "text"),
    "webtransport": ("bidirectional_stream", ""),
    "session": ("bidirectional_stream", ""),
    "bidi_stream": ("bidirectional_stream", ""),
    "unidi_client_stream": ("client_stream", ""),
    "unidi_server_stream": ("server_stream", ""),
    "datagram": ("bidirectional_stream", ""),
}


def _default_framing_spec_for_profile(profile: str) -> FramingSpec | None:
    defaults: dict[str, FramingSpec | None] = {
        "rest": JsonFramingSpec(),
        "jsonrpc": JsonRpcFramingSpec(),
        "stream": StreamFramingSpec(),
        "sse": SseFramingSpec(),
        "websocket": TextFramingSpec(),
        "session": None,
        "bidi_stream": None,
        "unidi_client_stream": None,
        "unidi_server_stream": None,
        "datagram": None,
        "webtransport": None,
    }
    try:
        return defaults[profile]
    except KeyError as exc:
        raise ValueError(f"unsupported binding profile {profile!r}") from exc


_PROFILE_BINDING_KIND: dict[tuple[str, str], str] = {
    ("http", "rest"): "http.rest",
    ("https", "rest"): "https.rest",
    ("http", "jsonrpc"): "http.jsonrpc",
    ("https", "jsonrpc"): "https.jsonrpc",
    ("http", "stream"): "http.stream",
    ("https", "stream"): "https.stream",
    ("http", "sse"): "http.sse",
    ("https", "sse"): "https.sse",
    ("ws", "websocket"): "ws",
    ("wss", "websocket"): "wss",
    ("webtransport", "webtransport"): "webtransport",
    ("webtransport", "session"): "webtransport",
    ("webtransport", "bidi_stream"): "webtransport",
    ("webtransport", "unidi_client_stream"): "webtransport",
    ("webtransport", "unidi_server_stream"): "webtransport",
    ("webtransport", "datagram"): "webtransport",
}


def binding_kind_for(*, proto: str, profile: str) -> str:
    try:
        return _PROFILE_BINDING_KIND[(proto, profile)]
    except KeyError as exc:
        raise ValueError(
            f"unsupported binding profile {profile!r} for proto {proto!r}"
        ) from exc


def validate_app_framing_for_binding(
    *,
    binding_kind: str,
    framing: FramingSpec | None,
    subprotocols: tuple[str, ...] = (),
) -> FramingSpec | None:
    allowed = APP_LEVEL_FRAMING_SUPPORT.get(binding_kind)
    if allowed is None:
        raise ValueError(f"unsupported binding kind {binding_kind!r}")
    if not allowed:
        if framing is not None:
            raise ValueError(
                f"binding {binding_kind!r} does not carry app-level framing"
            )
        return None
    selected_spec = normalize_framing_spec(framing)
    selected = selected_spec.kind
    if selected not in allowed:
        raise ValueError(
            f"unsupported app-level framing {selected!r} for binding {binding_kind!r}"
        )
    if selected in {"jsonrpc", "ndjson"} and binding_kind in {"ws", "wss"}:
        lowered = tuple(
            item.token if hasattr(item, "token") else str(item).lower()
            for item in subprotocols
        )
        if lowered and selected not in lowered:
            raise ValueError(
                f"WebSocket {selected} framing conflicts with subprotocols; "
                f"expected '{selected}'."
            )
    if selected == "ndjson" and "jsonrpc" in binding_kind:
        raise ValueError("ndjson is not a JSON-RPC framing substitute")
    return selected_spec


def derive_session_metadata_for_framing(
    *,
    binding_kind: str,
    framing: FramingSpec | None,
    subprotocols: tuple[str, ...] = (),
) -> dict[str, object]:
    spec = normalize_framing_spec(framing)
    lowered = tuple(
        item.token if hasattr(item, "token") else str(item).lower()
        for item in subprotocols
    )
    metadata: dict[str, object] = {
        "framing_kind": spec.kind,
        "framing_spec": spec.__class__.__name__,
    }
    if binding_kind in {"ws", "wss"} and spec.required_subprotocol:
        if lowered and spec.required_subprotocol not in lowered:
            raise ValueError(
                f"WebSocket {spec.kind} framing conflicts with subprotocols; "
                f"expected '{spec.required_subprotocol}'."
            )
        metadata["required_subprotocol"] = spec.required_subprotocol
        metadata["subprotocols"] = lowered or (spec.required_subprotocol,)
    return metadata


def derive_websocket_subprotocols(
    *,
    framing: FramingSpec | None,
    subprotocols: tuple[str, ...] = (),
) -> tuple[str, ...]:
    metadata = derive_session_metadata_for_framing(
        binding_kind="ws",
        framing=framing,
        subprotocols=subprotocols,
    )
    fallback = tuple(
        item.token if hasattr(item, "token") else str(item).lower()
        for item in subprotocols
    )
    return tuple(metadata.get("subprotocols", fallback))  # type: ignore[arg-type]


def derive_websocket_subprotocol_for_framing(
    framing: FramingSpec | None,
) -> str | None:
    selected = normalize_framing_spec(framing).kind
    if selected in {"jsonrpc", "ndjson"}:
        return selected
    return None


def validate_binding_profile_exchange(
    *,
    binding_kind: str,
    exchange: str | None,
) -> str:
    allowed = BINDING_PROFILE_EXCHANGE_SUPPORT.get(binding_kind)
    if allowed is None:
        raise ValueError(f"unsupported binding kind {binding_kind!r}")
    selected = normalize_exchange(exchange or allowed[0])
    if selected not in allowed:
        raise ValueError(
            f"unsupported exchange {selected!r} for binding {binding_kind!r}"
        )
    return selected


def webtransport_lane_for_profile(profile: str | None) -> str:
    selected = str(profile or "webtransport")
    if selected == "webtransport":
        return "session"
    if selected == "message":
        raise ValueError("WebTransport does not support a native message lane")
    if selected not in WEBTRANSPORT_NATIVE_LANES:
        raise ValueError(f"unsupported WebTransport lane {selected!r}")
    return selected


def webtransport_runtime_family(lane: str) -> str:
    selected = webtransport_lane_for_profile(lane)
    if selected == "session":
        return "session"
    if selected == "datagram":
        return "datagram"
    return "stream"


def validate_webtransport_inner_framing(
    *,
    lane: str,
    inner_framing: FramingSpec | None,
) -> FramingSpec | None:
    selected_lane = webtransport_lane_for_profile(lane)
    if inner_framing is None:
        return None
    selected_spec = normalize_framing_spec(inner_framing)
    selected = selected_spec.kind
    allowed = WEBTRANSPORT_INNER_FRAMING_SUPPORT[selected_lane]
    if not allowed:
        raise ValueError("WebTransport session lane does not carry app-level framing")
    if selected not in allowed:
        raise ValueError(
            f"unsupported WebTransport inner framing {selected!r} for lane {selected_lane!r}"
        )
    return selected_spec


def validate_webtransport_lane_exchange(*, lane: str, exchange: str | None) -> str:
    selected_lane = webtransport_lane_for_profile(lane)
    selected_exchange = normalize_exchange(exchange)
    expected = WEBTRANSPORT_LANE_EXCHANGES[selected_lane]
    if selected_exchange != expected:
        raise ValueError(
            f"invalid WebTransport exchange {selected_exchange!r} for lane "
            f"{selected_lane!r}; expected {expected!r}"
        )
    return selected_exchange
