from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import replace
from typing import Any, Callable

from tigrbl_concrete._concrete._route import (
    compile_path,
    ensure_route_ops_model,
    upsert_route_opspec,
)
from tigrbl_core._spec.binding_spec import (
    FramingSpec,
    WsBindingSpec,
    framing_kind,
    framing_spec_from_kind,
)
from tigrbl_core._spec.op_spec import OpSpec
from tigrbl_runtime.channel import RuntimeWebSocketRoute, WebSocketSession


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


def websocket_session_ops(
    ops: Iterable[OpSpec], *, prefix: str = ""
) -> Iterator[OpSpec]:
    """Resolve standalone session bindings relative to their mount."""
    for op in ops:
        session = getattr(op, "handler", None)
        if not isinstance(session, WebSocketSession):
            continue
        bindings = op.bindings
        if len(bindings) != 1 or not isinstance(bindings[0], WsBindingSpec):
            raise ValueError(f"WebSocket session {op.alias!r} requires one WsBindingSpec")
        binding = bindings[0]
        if not binding.path.startswith("/"):
            raise ValueError(f"WebSocket session {op.alias!r} requires an absolute path")
        if op.exchange != binding.exchange:
            raise ValueError(f"WebSocket session {op.alias!r} requires matching exchanges")
        if prefix:
            path = f"{prefix}{binding.path}" if binding.path != "/" else prefix
            op = replace(op, bindings=(replace(binding, path=path),))
        yield op


def lower_websocket_sessions(
    owner: Any, ops: Iterable[OpSpec], *, prefix: str = ""
) -> None:
    """Materialize explicitly bound standalone session operations."""
    for op in websocket_session_ops(ops, prefix=prefix):
        _install_websocket_operation(owner, op, op.bindings[0], op.handler.endpoint)


def _install_websocket_operation(
    router: Any,
    op: OpSpec,
    binding: WsBindingSpec,
    endpoint: Callable[..., Any],
    *,
    handler_step: Callable[..., Any] | None = None,
) -> None:
    if ensure_route_ops_model(router) is None:
        return
    path = binding.path
    framing = framing_kind(binding.framing)
    routes = getattr(router, "websocket_routes", None)
    if isinstance(routes, list) and not any(
        route.path_template == path and route.name == op.alias for route in routes
    ):
        pattern, param_names = compile_path(path)
        routes.append(
            RuntimeWebSocketRoute(
                path_template=path,
                pattern=pattern,
                param_names=param_names,
                handler=endpoint,
                name=op.alias,
                protocol=binding.proto,
                exchange=binding.exchange,
                framing=framing,
                summary=op.extra.get("summary"),
                description=op.extra.get("description"),
                tags=list(op.tags) or None,
            )
        )
    if handler_step is None:
        session = WebSocketSession(endpoint)

        async def run_session(ctx: Any) -> None:
            await session(ctx)

        handler_step = run_session

    setattr(handler_step, "__tigrbl_websocket_endpoint__", endpoint)
    setattr(handler_step, "__tigrbl_websocket_path__", path)
    setattr(handler_step, "__tigrbl_websocket_protocol__", binding.proto)
    setattr(
        handler_step,
        "__tigrbl_websocket_exchange__",
        binding.exchange,
    )
    setattr(handler_step, "__tigrbl_websocket_framing__", framing)
    setattr(
        handler_step,
        "__tigrbl_websocket_subprotocols__",
        binding.subprotocols,
    )
    setattr(
        handler_step,
        "__tigrbl_websocket_exact__",
        "{" not in path and "}" not in path,
    )

    upsert_route_opspec(router, op, handler_step=handler_step)


__all__ = [
    "lower_websocket_sessions",
    "register_runtime_websocket_route",
    "websocket_session_ops",
]
