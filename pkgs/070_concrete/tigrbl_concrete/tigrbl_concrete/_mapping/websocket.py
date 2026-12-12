from __future__ import annotations

from typing import Any, Callable

from tigrbl_core._spec.binding_spec import (
    FramingSpec,
    WsBindingSpec,
    framing_spec_from_kind,
)
from tigrbl_core._spec.op_spec import OpSpec
from tigrbl_atoms.atoms.session.websocket import WebSocketSession


def register_runtime_websocket_route(
    router: Any,
    *,
    path: str,
    alias: str,
    endpoint: Callable[..., Any],
    handler_step: Callable[..., Any] | None = None,
    protocol: str = "ws",
    exchange: str = "bidirectional_stream",
    framing: FramingSpec | str = "text",
    subprotocols: tuple[str, ...] | None = None,
) -> None:
    """Register a websocket endpoint as a runtime-owned operation."""
    binding = WsBindingSpec(
        proto=protocol,
        path=(path if path.startswith("/") else f"/{path}").rstrip("/") or "/",
        exchange=exchange,
        framing=framing_spec_from_kind(framing),
        subprotocols=tuple(subprotocols or ()),
    )
    op = OpSpec(
        alias=alias,
        target="custom",
        arity="collection",
        persist="skip",
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
        exchange=binding.exchange,
        subevents=("connect", "receive", "emit", "complete", "disconnect"),
        bindings=(binding,),
    )
    _install_websocket_operation(router, op, binding, endpoint, handler_step=handler_step)


def _install_websocket_operation(owner, op, binding, endpoint, *, handler_step=None):
    from .bound_ops import install_bound_op
    install_bound_op(owner, op, binding, handler_step or WebSocketSession(endpoint), endpoint)
