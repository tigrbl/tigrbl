from __future__ import annotations

from uuid import uuid4

from tigrbl_atoms.atoms.ingress.identity import invocation_identity

from collections.abc import Mapping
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
from .session_lifecycle import SessionTermination
from .chain import run_session_chain
from .binding_lookup import _binding_path, _binding_proto, _op_bindings

from tigrbl_protocols import (
    error_response as _jsonrpc_error,
    result_response as _jsonrpc_result,
)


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
    trace: Any,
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
        "ctx": _session_rpc_context(
            payload, request_id, session_ctx, message_identity, item_index
        )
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
            realtime["subscription_ack_version"] = getattr(
                binding, "subscription_ack_version", 1
            )
            kwargs["ctx"]["realtime"] = realtime
            break
    if _op_tx_scope(model, alias) == "none":
        kwargs["db"] = {}
    app = _ctx_get(session_ctx, "app")
    sink = getattr(router, "trace_sink", None) or getattr(app, "trace_sink", None)
    execution = trace.OperationTrace() if sink is not None else None
    if execution is not None:
        execution.start(model, alias)
    outcome = "failed"
    try:
        with trace.operation_trace_scope(execution):
            result = await rpc_call(model, alias, params, **kwargs)
        # Packed operation dispatch can return the encoded HTTP-style transport
        # response. Unwrap that response before serializing the WebSocket reply.
        if (
            isinstance(result, Mapping)
            and isinstance(result.get("body"), bytes)
            and isinstance(result.get("status_code"), int)
            and "body_iterator" in result
            and "path" in result
            and result["body_iterator"] is None
            and result["path"] is None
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
            trace.emit_operation_trace(sink, "WebSocket", identity, execution)
    if "id" not in payload:
        return None
    return reply


async def _dispatch_jsonrpc_decoded(
    router: Any,
    payload: Any,
    *,
    trace: Any,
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
                trace=trace,
                session_ctx=session_ctx,
                message_identity=message_identity,
                item_index=item_index,
            )
            if response is not None:
                responses.append(response)
        return responses or None
    return await _dispatch_jsonrpc_payload(
        router,
        payload,
        trace=trace,
        session_ctx=session_ctx,
        message_identity=message_identity,
    )


def build_websocket_jsonrpc_session_handler(
    router: Any,
    *,
    trace: Any,
    subprotocol: str = "jsonrpc",
    realtime_broker: Any = None,
) -> Any:
    """Build a record-driven WebSocket JSON-RPC session handler step."""

    async def receive_record(ctx):
        await _websocket_transport.receive(ctx)
        if ctx["temp"]["websocket"].get("disconnected"):
            return None
        return decode_record

    async def decode_record(ctx):
        state = ctx["temp"]["websocket"]
        try:
            decoded = await _jsonrpc_framing.decode(ctx)
            response = await _dispatch_jsonrpc_decoded(
                router, decoded, session_ctx=ctx, trace=trace
            )
        except ValueError:
            response = _jsonrpc_error(-32700, "Parse error", None)
        if response is None:
            return receive_record
        state["response"] = response
        return emit_record

    async def emit_record(ctx):
        await _jsonrpc_framing.encode(ctx)
        await _websocket_transport.emit(ctx)
        return receive_record

    async def _websocket_jsonrpc_session(ctx: Any) -> None:
        temp = ctx.get("temp")
        if not isinstance(temp, dict):
            temp = ctx["temp"] = {}
        ws_state = temp.setdefault("websocket", {})
        realtime_state = temp.setdefault("realtime", {})
        carrier = temp.get("identity", {})
        session_id = ws_state.setdefault(
            "session_id",
            carrier.get("transport_session_id") or uuid4().hex,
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
            if (
                isinstance(scope, Mapping)
                and subprotocol is not None
                and subprotocol not in (scope.get("subprotocols") or ())
            ):
                await _websocket_transport.close(ctx, code=1008)
                if isinstance(getattr(channel, "state", None), dict):
                    channel.state["transport_sent"] = True
                return
            await _websocket_transport.accept(ctx, subprotocol=subprotocol)
            channel_state = getattr(channel, "state", None)
            if isinstance(channel_state, dict):
                channel_state["transport_sent"] = True
            await run_session_chain(ctx, receive_record)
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
        "atom:websocket:jsonrpc:session",
    )
    setattr(
        _websocket_jsonrpc_session,
        "__tigrbl_atom_name__",
        "websocket.jsonrpc.session",
    )
    _websocket_jsonrpc_session.__tigrbl_inner_rpc_router__ = router
    return _websocket_jsonrpc_session
