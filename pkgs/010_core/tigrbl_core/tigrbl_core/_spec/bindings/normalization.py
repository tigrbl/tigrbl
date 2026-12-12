from __future__ import annotations

from typing import Any

from .binding_spec import TransportBindingSpec
from .http_spec import (
    HTTPBindingSpec,
    HttpJsonRpcBindingSpec,
    HttpJsonRpcProtocolBindingSpec,
    HttpRestBindingSpec,
    HttpRestProtocolBindingSpec,
    HttpStreamBindingSpec,
    SseBindingSpec,
)
from .message_spec import DatagramBindingSpec, MessageBindingSpec
from .profiles import binding_kind_for
from .websocket_spec import (
    WebSocketBindingSpec,
    WebSocketProtocolBindingSpec,
    WsBindingSpec,
)
from .webtransport_spec import WebTransportBindingSpec, WebTransportProtocolBindingSpec


def canonical_binding_kind(binding: TransportBindingSpec | MappingLike) -> str:
    if isinstance(
        binding,
        (
            HttpRestProtocolBindingSpec,
            HttpJsonRpcProtocolBindingSpec,
            WebSocketProtocolBindingSpec,
            WebTransportProtocolBindingSpec,
        ),
    ):
        return str(binding.proto)
    if isinstance(binding, HTTPBindingSpec):
        return binding_kind_for(proto=binding.proto, profile=binding.profile)
    if isinstance(binding, WebSocketBindingSpec):
        return binding.proto
    if isinstance(
        binding,
        (
            HttpRestBindingSpec,
            HttpJsonRpcBindingSpec,
            HttpStreamBindingSpec,
            SseBindingSpec,
            WsBindingSpec,
            WebTransportBindingSpec,
        ),
    ):
        return str(binding.proto)
    if isinstance(binding, dict):
        return _canonical_binding_kind_from_mapping(binding)
    return str(getattr(binding, "proto", ""))


def normalize_binding_spec(
    binding: TransportBindingSpec,
) -> (
    HTTPBindingSpec
    | WebSocketBindingSpec
    | WebTransportBindingSpec
    | WebTransportProtocolBindingSpec
    | MessageBindingSpec
    | DatagramBindingSpec
):
    if isinstance(binding, WebTransportProtocolBindingSpec):
        return binding
    if isinstance(binding, HttpRestProtocolBindingSpec):
        proto = "https" if binding.proto == "https.rest" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="rest",
            path=binding.path,
            methods=binding.methods,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, HttpJsonRpcProtocolBindingSpec):
        proto = "https" if binding.proto == "https.jsonrpc" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="jsonrpc",
            rpc_method=binding.method,
            path=binding.path,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, WebSocketProtocolBindingSpec):
        return WebSocketBindingSpec(
            proto=binding.proto,
            path=binding.path,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(
        binding,
        (
            HTTPBindingSpec,
            WebSocketBindingSpec,
            WebTransportBindingSpec,
            MessageBindingSpec,
            DatagramBindingSpec,
        ),
    ):
        return binding
    if isinstance(binding, HttpRestBindingSpec):
        proto = "https" if binding.proto == "https.rest" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="rest",
            path=binding.path,
            methods=binding.methods,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, HttpJsonRpcBindingSpec):
        proto = "https" if binding.proto == "https.jsonrpc" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="jsonrpc",
            rpc_method=binding.rpc_method,
            endpoint=binding.endpoint,
            path=binding.path,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, HttpStreamBindingSpec):
        proto = "https" if binding.proto == "https.stream" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="stream",
            path=binding.path,
            methods=binding.methods,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, SseBindingSpec):
        proto = "https" if binding.proto == "https.sse" else "http"
        return HTTPBindingSpec(
            proto=proto,
            profile="sse",
            path=binding.path,
            methods=binding.methods,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    if isinstance(binding, WsBindingSpec):
        return WebSocketBindingSpec(
            proto=binding.proto,
            path=binding.path,
            subprotocols=binding.subprotocols,
            protocol=binding.protocol,
            negotiation=binding.negotiation,
            exchange=binding.exchange,
            framing=binding.framing,
        )
    raise TypeError(f"unsupported binding spec {type(binding)!r}")


MappingLike = dict[str, Any]


def _canonical_binding_kind_from_mapping(binding: MappingLike) -> str:
    kind = binding.get("kind") or binding.get("proto")
    profile = binding.get("profile")
    if kind in {"http", "https", "ws", "wss", "webtransport"} and profile:
        return binding_kind_for(proto=str(kind), profile=str(profile))
    if kind == "websocket":
        return str(binding.get("proto") or "ws")
    if kind == "http.rest":
        return "http.rest"
    if kind == "https.rest":
        return "https.rest"
    if kind == "http.jsonrpc":
        return "http.jsonrpc"
    if kind == "https.jsonrpc":
        return "https.jsonrpc"
    if kind == "http.stream":
        return "http.stream"
    if kind == "https.stream":
        return "https.stream"
    if kind == "http.sse":
        return "http.sse"
    if kind == "https.sse":
        return "https.sse"
    if kind in {"ws", "wss", "webtransport"}:
        return str(kind)
    return str(kind or "")
