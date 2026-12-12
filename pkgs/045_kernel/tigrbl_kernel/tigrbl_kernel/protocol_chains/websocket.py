from __future__ import annotations

from uuid import uuid4

from tigrbl_atoms.atoms.ingress.identity import invocation_identity

from collections.abc import Iterable, Mapping
from typing import Any

from tigrbl_atoms.atoms.framing import websocket_jsonrpc as _jsonrpc_framing
from tigrbl_atoms.atoms.framing.codec import decode_frame
from tigrbl_atoms.atoms.transport import websocket as _websocket_transport
from tigrbl_atoms.atoms.transport.asgi_channel import (
    disconnect_presentation_hub,
    disconnect_realtime_broker,
)
from tigrbl_typing.status.converters import http_exc_to_rpc
from tigrbl_typing.status.exceptions import HTTPException
from ..session_lifecycle import SessionTermination
from ..trace import OperationTrace, emit_operation_trace, operation_trace_scope

ANCHORS: tuple[str, ...] = (
    "transport.accept",
    "transport.receive",
    "framing.decode",
    "CALL_HANDLER",
    "framing.encode",
    "transport.emit",
    "transport.close",
)

SESSION_LIFECYCLE_PHASES: tuple[str, ...] = (
    "SESSION_OPEN",
    "POST_SESSION_OPEN",
    "MESSAGE_RECEIVE",
    "INGRESS_PARSE",
    "INGRESS_DISPATCH",
    "SECURITY",
    "DEPENDENCIES",
    "PRE_TX_BEGIN",
    "START_TX",
    "PRE_HANDLER",
    "HANDLER",
    "POST_HANDLER",
    "PRE_COMMIT",
    "TX_COMMIT",
    "POST_COMMIT",
    "EGRESS_SHAPE",
    "EGRESS_FINALIZE",
    "POST_RESPONSE",
    "PRE_SESSION_CLOSE",
    "SESSION_CLOSE",
    "POST_SESSION_CLOSE",
)

SESSION_STRUCTURAL_PHASES: tuple[str, ...] = (
    "SESSION_OPEN",
    "MESSAGE_RECEIVE",
    "SESSION_CLOSE",
)

SESSION_HOOK_PHASES: tuple[str, ...] = (
    "POST_SESSION_OPEN",
    "PRE_SESSION_CLOSE",
    "POST_SESSION_CLOSE",
)

CORE_REALTIME_ATOMS: tuple[str, ...] = (
    "transport.accept",
    "transport.receive",
    "transport.emit",
    "transport.close",
    "framing.decode",
    "framing.encode",
    "dispatch.binding.match",
    "dispatch.binding.parse",
    "subscription.register",
    "subscription.unregister",
    "publish.prepare",
    "publish.enqueue",
    "publish.fanout",
)

ATOM_PHASE_PLACEMENT: dict[str, str] = {
    "transport.accept": "SESSION_OPEN",
    "transport.receive": "MESSAGE_RECEIVE",
    "dispatch.binding.match": "INGRESS_DISPATCH",
    "dispatch.binding.parse": "INGRESS_DISPATCH",
    "framing.decode": "INGRESS_PARSE",
    "subscription.register": "POST_COMMIT",
    "subscription.unregister": "PRE_SESSION_CLOSE",
    "publish.prepare": "POST_COMMIT",
    "publish.enqueue": "POST_COMMIT",
    "publish.fanout": "EGRESS_FINALIZE",
    "framing.encode": "EGRESS_FINALIZE",
    "transport.emit": "EGRESS_FINALIZE",
    "transport.close": "SESSION_CLOSE",
}

PUBLISH_POLICY: dict[str, object] = {
    "automatic_for_oltp": False,
    "publish_only_op": True,
    "create_only_publishes": False,
    "create_and_publish_requires_effect": True,
    "rollback_suppresses_publish": True,
    "placement": {
        "HANDLER": ("publish.intent",),
        "POST_COMMIT": ("publish.prepare", "publish.enqueue"),
        "EGRESS_FINALIZE": ("publish.fanout", "framing.encode", "transport.emit"),
        "POST_RESPONSE": ("cleanup.metrics",),
    },
}

SUBSCRIBE_POLICY: dict[str, object] = {
    "operation_shape": "finite_request_response",
    "ack_framing": "jsonrpc",
    "owns_receive_loop": False,
    "registration": {"atom": "subscription.register", "phase": "POST_COMMIT"},
    "cleanup": {"atom": "subscription.unregister", "phase": "PRE_SESSION_CLOSE"},
}


def _binding_framing(binding: Mapping[str, Any]) -> str:
    framing = (
        binding.get("framing", "text")
        if isinstance(binding, Mapping)
        else getattr(binding, "framing", "text")
    )
    if isinstance(framing, str):
        return framing.lower()
    name = type(framing).__name__.lower()
    if "jsonrpc" in name:
        return "jsonrpc"
    if "ndjson" in name:
        return "ndjson"
    if "text" in name:
        return "text"
    return name


def _binding_path(binding: Mapping[str, Any]) -> str | None:
    if isinstance(binding, Mapping):
        path = binding.get("path") or binding.get("connect_path")
    else:
        path = getattr(binding, "path", None) or getattr(
            binding,
            "connect_path",
            None,
        )
    return str(path) if path is not None else None


def _op_bindings(op: Any) -> tuple[Any, ...]:
    bindings = (
        op.get("bindings", ())
        if isinstance(op, Mapping)
        else getattr(op, "bindings", ())
    )
    return tuple(bindings or ())


def _op_alias(op: Any) -> str:
    alias = op.get("alias") if isinstance(op, Mapping) else getattr(op, "alias", None)
    if not isinstance(alias, str) or not alias:
        raise ValueError("websocket jsonrpc op requires alias")
    return alias


def _op_method(op: Any) -> str:
    if isinstance(op, Mapping):
        method = (
            op.get("op_method")
            or op.get("op_id")
            or op.get("identity")
            or op.get("canonical_identity")
            or op.get("name")
        )
    else:
        method = (
            getattr(op, "op_method", None)
            or getattr(op, "op_id", None)
            or getattr(op, "identity", None)
            or getattr(op, "canonical_identity", None)
            or getattr(op, "name", None)
        )
        if method is None:
            table = getattr(op, "table", None)
            table_name = getattr(table, "__name__", None)
            alias = getattr(op, "alias", None)
            if table_name and alias:
                method = f"{table_name}.{alias}"
            elif alias:
                method = str(alias)
    if not isinstance(method, str) or not method:
        raise ValueError("websocket jsonrpc op requires canonical op identity")
    return method


def _table_identity(table: Any) -> str:
    name = getattr(table, "name", None)
    if isinstance(name, str) and name:
        return name
    model = getattr(table, "model", None)
    model_name = getattr(model, "__name__", None)
    if isinstance(model_name, str) and model_name:
        return model_name
    model_ref = getattr(table, "model_ref", None)
    if isinstance(model_ref, str) and model_ref:
        return model_ref.rsplit(":", 1)[-1].rsplit(".", 1)[-1]
    resource = getattr(table, "resource", None)
    if isinstance(resource, str) and resource:
        return resource
    raise ValueError("websocket jsonrpc table requires name, model, or model_ref")


def _binding_proto(binding: Any) -> str:
    if isinstance(binding, Mapping):
        proto = binding.get("proto") or binding.get("protocol") or "ws"
    else:
        proto = getattr(binding, "proto", None) or getattr(binding, "protocol", None)
    return str(proto or "ws").lower()


def _register_jsonrpc_op(
    endpoint: dict[str, Any],
    *,
    path: str,
    method: str,
    op: Any,
) -> None:
    for binding in _op_bindings(op):
        if _binding_path(binding) != path:
            continue
        if _binding_proto(binding) not in {"ws", "wss", "websocket"}:
            continue
        if _binding_framing(binding) != "jsonrpc":
            continue
        if method in endpoint:
            raise ValueError(
                f"duplicate websocket jsonrpc registration for {path} {method}"
            )
        endpoint[method] = op


def compile_websocket_chain(binding: Mapping[str, Any]) -> dict[str, object]:
    scheme = binding.get("scheme", "ws")
    if scheme not in {"ws", "wss"}:
        raise ValueError("websocket scheme must be ws or wss")
    framing = _binding_framing(binding)
    tls = dict((binding.get("extensions") or {}).get("tls") or {})
    return {
        "binding": "wss" if scheme == "wss" else "websocket",
        "exchange": "bidirectional_stream",
        "family": "message",
        "path": binding.get("path"),
        "framing": framing,
        "anchors": ANCHORS,
        "lifecycle_phases": SESSION_LIFECYCLE_PHASES,
        "structural_phases": SESSION_STRUCTURAL_PHASES,
        "hook_phases": SESSION_HOOK_PHASES,
        "realtime_atoms": CORE_REALTIME_ATOMS,
        "atom_phase_placement": ATOM_PHASE_PLACEMENT,
        "subscribe_policy": SUBSCRIBE_POLICY,
        "publish_policy": PUBLISH_POLICY,
        "loop_region": {
            "loop_id": "websocket.receive",
            "role": "message",
            "break_conditions": ("websocket.disconnect",),
            "enter_phase": "MESSAGE_RECEIVE",
            "exit_target": "PRE_SESSION_CLOSE",
        },
        "close": {"code": 1000, "reason": ""},
        "scope_metadata": {
            "secure": scheme == "wss",
            "tls": tls,
        },
    }


def compile_websocket_jsonrpc_dispatch_index(
    *,
    path: str,
    ops: Iterable[Any] = (),
    tables: Iterable[Any] = (),
) -> dict[str, object]:
    endpoint: dict[str, Any] = {}
    for table in tables:
        table_name = _table_identity(table)
        for op in tuple(getattr(table, "ops", ()) or ()):
            _register_jsonrpc_op(
                endpoint,
                path=path,
                method=f"{table_name}.{_op_alias(op)}",
                op=op,
            )
    for op in ops:
        _register_jsonrpc_op(
            endpoint,
            path=path,
            method=_op_method(op),
            op=op,
        )
    return {
        "ws": {"exact": {path: "session_program"}},
        "ws.jsonrpc": {"endpoints": {path: endpoint}},
    }


def _jsonrpc_error(
    code: int,
    message: str,
    request_id: Any,
    *,
    data: Any | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "error": error, "id": request_id}


def _jsonrpc_result(result: Any, request_id: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "result": result, "id": request_id}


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


def _resolve_rpc_target(router: Any, method: str) -> tuple[Any, str] | None:
    table_name, sep, alias = method.partition(".")
    if not sep or not table_name or not alias:
        return None
    tables = getattr(router, "tables", None)
    if isinstance(tables, Mapping):
        model = tables.get(table_name)
        if isinstance(model, type):
            return model, alias
        for candidate in tables.values():
            if (
                isinstance(candidate, type)
                and getattr(candidate, "__name__", None) == table_name
            ):
                return candidate, alias
    return table_name, alias


def _op_tx_scope(model: Any, alias: str) -> str:
    ops = getattr(getattr(model, "ops", None), "all", ())
    for spec in tuple(ops or ()):
        if getattr(spec, "alias", None) == alias:
            return str(getattr(spec, "tx_scope", "inherit") or "inherit")
    return "inherit"


async def _dispatch_jsonrpc_payload(
    router: Any,
    payload: Any,
    *,
    session_ctx: Any = None,
    message_identity: Mapping[str, Any] | None = None,
    item_index: int | None = None,
) -> Any:
    if not isinstance(payload, Mapping) or payload.get("jsonrpc") != "2.0":
        return _jsonrpc_error(-32600, "Invalid Request", None)
    request_id = payload.get("id")
    method = payload.get("method")
    if not isinstance(method, str) or not method:
        return _jsonrpc_error(-32601, "Method not found", request_id)
    target = _resolve_rpc_target(router, method)
    if target is None:
        return _jsonrpc_error(-32601, "Method not found", request_id)
    params = payload.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, (dict, list, tuple)):
        return _jsonrpc_error(-32602, "Invalid params", request_id)
    model, alias = target
    rpc_call = getattr(router, "rpc_call", None)
    if not callable(rpc_call):
        return _jsonrpc_error(-32603, "Internal error", request_id)
    kwargs: dict[str, Any] = {
        "ctx": _session_rpc_context(payload, request_id, session_ctx, message_identity, item_index)
    }
    for spec in getattr(getattr(model, "ops", None), "all", ()) or ():
        if getattr(spec, "alias", None) != alias:
            continue
        channel = _ctx_get(session_ctx, "channel")
        for binding in _op_bindings(spec):
            if _binding_proto(binding) not in {"ws", "wss", "websocket"}:
                continue
            if _binding_path(binding) != getattr(channel, "path", None):
                continue
            realtime = dict(kwargs["ctx"].get("realtime", {}))
            realtime["subscription_ack_version"] = getattr(binding, "subscription_ack_version", 1)
            kwargs["ctx"]["realtime"] = realtime
            break
    if _op_tx_scope(model, alias) == "none":
        kwargs["db"] = {}
    app = _ctx_get(session_ctx, "app")
    sink = getattr(router, "trace_sink", None) or getattr(app, "trace_sink", None)
    execution = OperationTrace() if sink is not None else None
    if execution is not None:
        execution.start(model, alias)
    outcome = "failed"
    try:
        with operation_trace_scope(execution):
            result = await rpc_call(model, alias, params, **kwargs)
        # Packed operation dispatch can return the encoded HTTP-style transport
        # response. Unwrap that response before serializing the WebSocket reply.
        if (
            isinstance(result, Mapping)
            and isinstance(result.get("body"), bytes)
            and isinstance(result.get("status_code"), int)
            and "body_iterator" in result and "path" in result
            and result["body_iterator"] is None and result["path"] is None
        ):
            body = decode_frame("json", result["body"]) if result["body"] else None
            if result["status_code"] >= 400:
                raise HTTPException(status_code=result["status_code"], detail=body)
            result = body
        reply = _jsonrpc_result(result, request_id)
        outcome = "ok"
    except AttributeError:
        reply = _jsonrpc_error(-32601, "Method not found", request_id)
    except HTTPException as exc:
        code, message, data = http_exc_to_rpc(exc)
        reply = _jsonrpc_error(code, message, request_id, data=data)
    except Exception as exc:
        reply = _jsonrpc_error(
            -32603,
            "Internal error",
            request_id,
            data={"detail": str(exc)},
        )
    finally:
        identity = kwargs["ctx"].get("identity")
        if execution is not None and identity:
            execution.finish(outcome)
            emit_operation_trace(sink, "WebSocket", identity, execution)
    if "id" not in payload:
        return None
    return reply


async def _dispatch_jsonrpc_decoded(
    router: Any,
    payload: Any,
    *,
    session_ctx: Any = None,
) -> Any:
    state = _ctx_get(session_ctx, "temp", {})
    carrier = state.get("identity", {}) if isinstance(state, Mapping) else {}
    message_identity = invocation_identity(carrier, websocket=True)
    if isinstance(payload, list):
        responses = []
        for item_index, item in enumerate(payload):
            response = await _dispatch_jsonrpc_payload(
                router,
                item,
                session_ctx=session_ctx,
                message_identity=message_identity,
                item_index=item_index,
            )
            if response is not None:
                responses.append(response)
        return responses or None
    return await _dispatch_jsonrpc_payload(
        router, payload, session_ctx=session_ctx, message_identity=message_identity
    )


def build_websocket_jsonrpc_session_handler(
    router: Any,
    *,
    subprotocol: str = "jsonrpc",
    realtime_broker: Any = None,
) -> Any:
    """Build a kernel-owned WebSocket JSON-RPC session handler step."""

    async def _websocket_jsonrpc_session(ctx: Any) -> None:
        temp = ctx.get("temp")
        if not isinstance(temp, dict):
            temp = ctx["temp"] = {}
        ws_state = temp.setdefault("websocket", {})
        realtime_state = temp.setdefault("realtime", {})
        carrier = temp.get("identity", {})
        session_id = ws_state.setdefault(
            "session_id", carrier.get("transport_session_id") or uuid4().hex,
        )
        realtime_state.setdefault("session_id", session_id)
        channel = ctx.get("channel")
        realtime_state.setdefault("sink", channel)
        if realtime_broker is not None:
            realtime_state.setdefault("broker", realtime_broker)
        app = ctx.get("app")
        hub = getattr(app, "__presentation_hub__", None)
        termination = SessionTermination()
        try:
            scope = ctx.get("scope") or getattr(channel, "scope", None)
            if isinstance(scope, Mapping) and subprotocol is not None and subprotocol not in (scope.get("subprotocols") or ()):
                await _websocket_transport.close(ctx, code=1008)
                if isinstance(getattr(channel, "state", None), dict):
                    channel.state["transport_sent"] = True
                return
            await _websocket_transport.accept(ctx, subprotocol=subprotocol)
            channel_state = getattr(channel, "state", None)
            if isinstance(channel_state, dict):
                channel_state["transport_sent"] = True
            while True:
                await _websocket_transport.receive(ctx)
                if ws_state.get("disconnected"):
                    break
                try:
                    decoded = await _jsonrpc_framing.decode(ctx)
                    response = await _dispatch_jsonrpc_decoded(
                        router,
                        decoded,
                        session_ctx=ctx,
                    )
                except ValueError:
                    response = _jsonrpc_error(-32700, "Parse error", None)
                if response is None:
                    continue
                ws_state["response"] = response
                await _jsonrpc_framing.encode(ctx)
                await _websocket_transport.emit(ctx)
        except Exception as exc:
            temp["session_failure"] = exc
            raise
        finally:
            await termination.run(
                lambda: disconnect_realtime_broker(
                    realtime_state.get("broker"), realtime_state["session_id"]
                ),
                lambda: _websocket_transport.close(ctx),
                lambda: disconnect_presentation_hub(hub, realtime_state["session_id"]),
            )

    setattr(
        _websocket_jsonrpc_session,
        "__tigrbl_label",
        "kernel:websocket:jsonrpc:session",
    )
    setattr(
        _websocket_jsonrpc_session,
        "__tigrbl_atom_name__",
        "websocket.jsonrpc.session",
    )
    _websocket_jsonrpc_session.__tigrbl_inner_rpc_router__ = router
    return _websocket_jsonrpc_session


__all__ = [
    "ATOM_PHASE_PLACEMENT",
    "CORE_REALTIME_ATOMS",
    "PUBLISH_POLICY",
    "SESSION_HOOK_PHASES",
    "SESSION_LIFECYCLE_PHASES",
    "SESSION_STRUCTURAL_PHASES",
    "SUBSCRIBE_POLICY",
    "build_websocket_jsonrpc_session_handler",
    "compile_websocket_chain",
    "compile_websocket_jsonrpc_dispatch_index",
]
