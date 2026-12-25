from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from functools import partial
from typing import Any
from uuid import uuid4

from tigrbl_framing import RecordPlan
from tigrbl_atoms.atoms.ingress.batch import collect_replies
from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.session.binding_lookup import (
    _binding_path,
    _binding_proto,
    _op_bindings,
)
from tigrbl_atoms.atoms.session.invocation import (
    _ctx_get,
    session_context,
    session_error,
    staged_error,
    unwrap_standalone,
)
from tigrbl_atoms.atoms.transport import websocket as _websocket_transport
from tigrbl_atoms.atoms.transport.asgi_channel import (
    disconnect_presentation_hub,
    disconnect_realtime_broker,
)
from tigrbl_typing.status.exceptions import HTTPException

from ..session_lifecycle import SessionTermination, run_session_chain


def _resolve_target(router: Any, method: str) -> tuple[Any, str] | None:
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


async def _dispatch_item(
    frame,
    router: Any,
    payload: Any,
    *,
    trace: Any,
    resolve: Any,
    session_ctx: Any = None,
    message_identity: Mapping[str, Any] | None = None,
    item_index: int | None = None,
    carrier_name="WebSocket",
) -> Any:
    method = frame.selector(payload)
    if not isinstance(method, str) or not method:
        return frame.failure("invalid", payload)
    request_id = frame.correlation(payload)
    reply_required = frame.expects_reply(payload)
    state = (_ctx_get(session_ctx, "temp") or {}).get("websocket", {})
    atoms = state.get("_record_atoms") if item_index is None else None
    if atoms is None:
        target = resolve(session_ctx, method)
    else:
        with atoms.measure("dispatch.resolve", "INGRESS_DISPATCH"):
            target = resolve(session_ctx, method)
    if target is None:
        return frame.failure("unresolved", payload) if reply_required else None
    try:
        params = frame.payload(payload)
    except (ValueError, KeyError, TypeError):
        return frame.failure("parameters", payload) if reply_required else None
    model, alias, invoke, policy = target
    kwargs: dict[str, Any] = {
        "ctx": session_context(
            frame, payload, request_id, session_ctx, message_identity, item_index,
            reply_required=reply_required,
        )
    }
    if carrier_name != "HTTP":
        realtime = dict(kwargs["ctx"].get("realtime", {}))
        realtime["subscription_ack_version"] = policy["ack_version"]
        kwargs["ctx"]["realtime"] = realtime
    if policy["tx_scope"] == "none" and policy.get("requires_db") is not True:
        kwargs["db"] = {} if policy.get("standalone") else None
    app = _ctx_get(session_ctx, "app")
    sink = getattr(router, "trace_sink", None) or getattr(app, "trace_sink", None)
    execution = trace.OperationTrace() if sink is not None else None
    if execution is not None:
        if getattr(router, "trace_atoms", False) or getattr(app, "trace_atoms", False):
            execution.atoms = atoms or trace.AtomTrace()
        execution.start(model, alias)
    outcome = "failed"
    try:
        with trace.operation_trace_scope(execution):
            result = await invoke(params, **kwargs)
        if policy.get("standalone"):
            result = unwrap_standalone(result)
        if not reply_required:
            outcome = "ok"
            return None
        temp = kwargs["ctx"].get("temp", {})
        error = staged_error(temp, frame)
        if isinstance(error, Mapping):
            reply = frame.error(error, request_id)
        else:
            if atoms is None:
                reply = frame.result(result, request_id)
            else:
                with atoms.measure("application.frame", "EGRESS_SHAPE"):
                    reply = frame.result(result, request_id)
            outcome = "ok"
    except HTTPException as exc:
        reply = session_error(frame, exc, payload)
    except Exception:
        reply = frame.failure("internal", payload)
    finally:
        identity = kwargs["ctx"].get("identity")
        if execution is not None and identity:
            execution.finish(outcome)
            if atoms is None:
                trace.emit_operation_trace(sink, carrier_name, identity, execution)
            else:
                state["_pending_trace"] = (sink, identity, execution)
    return reply if reply_required else None


async def _dispatch_message(
    frame,
    router: Any,
    payload: Any,
    *,
    trace: Any,
    resolve: Any,
    session_ctx: Any = None,
    carrier_name="WebSocket",
    message_identity=None,
) -> Any:
    if message_identity is None:
        state = _ctx_get(session_ctx, "temp", {})
        carrier = state.get("identity", {}) if isinstance(state, Mapping) else {}
        message_identity = (
            carrier if "invocation_id" in carrier and "attempt_id" in carrier
            else invocation_identity(carrier, websocket=carrier_name == "WebSocket")
        )
    items = frame.batch(payload)
    if items is not None:

        async def dispatch(item_index, item):
            return await _dispatch_item(
                frame,
                router,
                item,
                trace=trace,
                resolve=resolve,
                session_ctx=session_ctx,
                message_identity=message_identity,
                item_index=item_index,
                carrier_name=carrier_name,
            )

        return await collect_replies(items, dispatch) or None
    return await _dispatch_item(
        frame,
        router,
        payload,
        trace=trace,
        resolve=resolve,
        session_ctx=session_ctx,
        message_identity=message_identity,
        carrier_name=carrier_name,
    )


def bind_message_session(
    router: Any,
    *,
    trace: Any,
    resolve: Any,
    adapter: Any = None,
    record: RecordPlan,
    subprotocol: str | None,
    text: bool = True,
    realtime_broker: Any = None,
) -> Any:
    """Build a record-driven WebSocket session handler step."""

    frame = record.application.invocation if record.application else None
    if frame is None:
        raise ValueError("message binding requires an invocation frame")
    label = record.application.capabilities.kind
    broker_factory = getattr(router, "__realtime_broker_factory__", None)
    if resolve is None:
        # Standalone handler callers supply their own operation adapter.
        def resolve(ctx, method, **_):
            target = _resolve_target(router, method)
            if target is None or not callable(adapter):
                return None
            model, alias = target
            channel = _ctx_get(ctx, "channel")
            version = next(
                (
                    getattr(binding, "subscription_ack_version", 1)
                    for spec in getattr(getattr(model, "ops", None), "all", ()) or ()
                    if getattr(spec, "alias", None) == alias
                    for binding in _op_bindings(spec)
                    if _binding_proto(binding) in {"ws", "wss", "websocket"}
                    and _binding_path(binding) == getattr(channel, "path", None)
                ),
                1,
            )
            policy = {
                "standalone": True,
                "tx_scope": _op_tx_scope(model, alias),
                "ack_version": version,
            }
            return (*target, partial(adapter, *target), policy)

    async def receive_record(ctx):
        if ctx["temp"]["websocket"].get("_trace_records"):
            atoms = trace.AtomTrace()
            with atoms.measure("transport.receive", "INGRESS_BEGIN"):
                await _websocket_transport.receive(ctx)
            if not ctx["temp"]["websocket"].get("disconnected"):
                ctx["temp"]["websocket"]["_record_atoms"] = atoms
        else:
            await _websocket_transport.receive(ctx)
        if ctx["temp"]["websocket"].get("disconnected"):
            return None
        return (
            traced_record if ctx["temp"]["websocket"].get("_trace_records") else process
        )

    async def traced_record(ctx):
        state = ctx["temp"]["websocket"]
        try:
            return await process(ctx, state.get("_record_atoms"))
        finally:
            state.pop("_record_atoms", None)
            pending = state.pop("_pending_trace", None)
            if pending is not None:
                sink, identity, execution = pending
                trace.emit_operation_trace(sink, "WebSocket", identity, execution)

    async def process(ctx, atoms=None):
        state = ctx["temp"]["websocket"]
        completed = []
        async with AsyncExitStack() as cleanup:
            try:
                data = _websocket_transport.message_bytes(state["message"])
                reader = state.get("_record_reader")
                if reader is None:
                    reader = state["_record_reader"] = record.bind_message_reader()
                if atoms is None:
                    decoded = reader(data)
                else:
                    with atoms.measure("application.decode", "INGRESS_PARSE"):
                        decoded = reader(data)
                state["decoded"] = decoded
            except ValueError:
                response = frame.failure("decode")
            else:
                response = await _dispatch_message(
                    frame,
                    router,
                    decoded,
                    session_ctx=ctx,
                    trace=trace,
                    resolve=partial(
                        resolve, defer_response=completed.append, cleanup=cleanup
                    ),
                )
            if response is not None:
                state["response"] = response
                writer = state.get("_record_writer")
                if writer is None:
                    writer = state["_record_writer"] = record.bind_writer()
                if atoms is None:
                    data = writer(response)
                else:
                    with atoms.measure("application.encode", "EGRESS_SHAPE"):
                        data = writer(response)
                state["outbound"] = (
                    _websocket_transport.text_message(data)
                    if text
                    else {"type": "websocket.send", "bytes": data}
                )
            # Match packed execution: finalize the response, run hooks, then send.
            for complete in completed:
                await complete()
            if response is not None:
                if atoms is None:
                    await _websocket_transport.emit(ctx)
                else:
                    with atoms.measure("transport.send", "EGRESS_FINALIZE"):
                        await _websocket_transport.emit(ctx)
        return receive_record

    async def _message_session(ctx: Any) -> None:
        temp = ctx.get("temp")
        if not isinstance(temp, dict):
            temp = ctx["temp"] = {}
        ws_state = temp.setdefault("websocket", {})
        # The close-only path needs neither a decoder nor an encoder.
        ws_state.pop("_record_reader", None)
        ws_state.pop("_record_writer", None)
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
        elif broker_factory is not None and "broker" not in realtime_state:
            realtime_state["broker_factory"] = broker_factory
        app = ctx.get("app")
        ws_state["_trace_records"] = bool(
            (
                getattr(router, "trace_atoms", False)
                or getattr(app, "trace_atoms", False)
            )
            and (
                getattr(router, "trace_sink", None) or getattr(app, "trace_sink", None)
            )
        )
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
            effects = []
            broker = realtime_state.get("broker")
            if broker is None and broker_factory is not None:
                broker = getattr(router, "__realtime_broker__", None)
            hub = getattr(app, "__presentation_hub__", None)
            if broker is not None:
                effects.append(
                    lambda: disconnect_realtime_broker(
                        broker, realtime_state["session_id"]
                    )
                )
            effects.append(lambda: _websocket_transport.close(ctx))
            if hub is not None:
                effects.append(
                    lambda: disconnect_presentation_hub(
                        hub, realtime_state["session_id"]
                    )
                )
            if broker is None and hub is None and ws_state.get("disconnected"):
                # Peer already closed. The close atom only sets terminal flags.
                await _websocket_transport.close(ctx)
            else:
                await SessionTermination().run(*effects)

    setattr(
        _message_session,
        "__tigrbl_label",
        f"atom:websocket:{label}:session",
    )
    setattr(
        _message_session,
        "__tigrbl_atom_name__",
        f"websocket.{label}.session",
    )
    _message_session.__tigrbl_carrier__ = True
    return _message_session
