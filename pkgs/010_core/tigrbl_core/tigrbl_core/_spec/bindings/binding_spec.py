from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

from ..serde import SerdeMixin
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
from .websocket_spec import (
    WebSocketBindingSpec,
    WebSocketProtocolBindingSpec,
    WsBindingSpec,
)
from .webtransport_spec import WebTransportBindingSpec, WebTransportProtocolBindingSpec

ProtocolBindingSpec = Union[
    HttpRestProtocolBindingSpec,
    HttpJsonRpcProtocolBindingSpec,
    WebSocketProtocolBindingSpec,
    WebTransportProtocolBindingSpec,
    HTTPBindingSpec,
    WebSocketBindingSpec,
    HttpRestBindingSpec,
    HttpJsonRpcBindingSpec,
    HttpStreamBindingSpec,
    SseBindingSpec,
    WsBindingSpec,
    WebTransportBindingSpec,
    MessageBindingSpec,
    DatagramBindingSpec,
]

TransportBindingSpec = ProtocolBindingSpec


@dataclass(frozen=True, slots=True)
class BindingSpec(SerdeMixin):
    """Named binding declaration used for registry composition."""

    name: str
    spec: TransportBindingSpec


@dataclass(slots=True)
class BindingRegistrySpec(SerdeMixin):
    """Simple in-memory registry for named transport bindings."""

    _bindings: dict[str, BindingSpec] = field(default_factory=dict)

    def register(self, binding: BindingSpec) -> None:
        self._bindings[binding.name] = binding

    def get(self, name: str) -> Optional[BindingSpec]:
        return self._bindings.get(name)

    def values(self) -> tuple[BindingSpec, ...]:
        return tuple(self._bindings.values())
