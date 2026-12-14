from __future__ import annotations

from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type

from collections import deque
from typing import Any, Mapping

from tigrbl_atoms.atoms.transport.asgi_channel import (
    session_payload_events as _session_payload_events,
    webtransport_payload_event as _webtransport_payload_event,
    webtransport_structured_payload_events as _webtransport_structured_payload_events,
)
from tigrbl_atoms.atoms.session.webtransport_events import (
    validate_webtransport_event_payload,
)
from tigrbl_atoms.runtime_channel import WebTransportSessionState

from ._asgi_webtransport import (
    _run_webtransport_hooks,
    project_payload,
    _trace_webtransport_event,
    _webtransport_scope_session_id,
    _webtransport_scope_state,
)


def _webtransport_event_projection(ctx: Any) -> Mapping[str, Any]:
    projection = ctx.get("channel_event_projection")
    if isinstance(projection, Mapping):
        return projection
    channel = ctx.get("channel")
    state = getattr(channel, "state", None) if channel is not None else None
    if isinstance(state, dict):
        projection = state.get("event_projection")
        if isinstance(projection, Mapping):
            return projection
    return {}


def _is_receive_only_webtransport_stream(ctx: Any) -> bool:
    projection = _webtransport_event_projection(ctx)
    if (
        projection.get("lane") == "unidi_client_stream"
        or projection.get("exchange") == "client_stream"
    ):
        return True
    message = ctx.get("channel_message")
    return bool(
        isinstance(message, Mapping)
        and message.get("type") == "webtransport.stream.receive"
        and message.get("stream_direction") == "client_to_server"
    )


def _validate_receive_only_webtransport_output(payload: Any) -> None:
    if payload is None:
        return
    if not isinstance(payload, Mapping) or not any(
        key in payload
        for key in ("bidirectional_streams", "unidirectional_streams", "datagrams")
    ):
        raise ValueError(
            "cannot automatically reply on a client_to_server WebTransport stream; "
            "return None or emit an explicit server_to_client stream or datagram"
        )
    if payload.get("bidirectional_streams"):
        raise ValueError(
            "bidirectional_streams output is invalid for a client_to_server "
            "WebTransport stream; use unidirectional_streams or datagrams"
        )


async def _send_session_payload(
    env: Any,
    payload: Any,
    *,
    accept_type: str,
    send_type: str,
    close_type: str,
) -> None:
    send = getattr(env, "send", None)
    if not callable(send):
        return
    for event in _session_payload_events(
        payload,
        accept_type=accept_type,
        send_type=send_type,
        close_type=close_type,
    ):
        await send(event)


async def emit_stream_event(session, shared_state, ctx, send, event):
    projection = None
    if isinstance(session, WebTransportSessionState):
        projection = project_payload(session, str(event.get("type")), "send", event)
    if not shared_state.get("_observe_events", True):
        await send(event)
        return
    metadata = _trace_webtransport_event(
        shared_state,
        direction="send",
        phase="transport.emit",
        message=event,
        projection=projection,
    )
    await _run_webtransport_hooks(
        shared_state, ctx, metadata=metadata, direction="send", message=event
    )
    await send(event)


def _bound_control_event(session, shared_state, message, session_id, payload):
    """Reuse only immutable lane metadata. Every send gets a fresh event."""
    if (
        type(payload) is not dict
        or payload.get("jsonrpc") != "2.0"
        or message.get("framing") != "jsonrpc"
        or message.get("type") != "webtransport.stream.receive"
        or message.get("stream_direction") != "bidi"
        or message.get("stream_initiator", "client") != "client"
        or not isinstance(session, WebTransportSessionState)
    ):
        return None
    stream_id = message.get("stream_id")
    lane = session.streams.get(str(stream_id))
    if lane is None or lane.rpc_projection is None:
        return None
    binding = lane.rpc_reply
    writer = shared_state.get("_rpc_writer")
    if binding is not None and binding[0] is writer:
        template = binding[1]
        if template["session_id"] == session_id and template["stream_id"] == stream_id:
            event = template.copy()
            event["data"] = writer(payload)
            return event
    if writer is None:
        from ...framing.jsonrpc_records import bind_jsonrpc_writer

        writer = shared_state["_rpc_writer"] = bind_jsonrpc_writer()
    template = {
        "type": "webtransport.stream.send",
        "session_id": session_id,
        "stream_id": stream_id,
        "stream_direction": "bidi",
        "stream_initiator": "client",
        "framing": "jsonrpc",
        "more": True,
    }
    binding = lane.rpc_reply = (writer, template)
    return dict(binding[1], data=writer(payload))


async def close_unobserved_session(env, state, event):
    """Validate the peer and use the normal close emitter without a channel view."""
    expected = state["session"].session_id
    if str(event.get("session_id") or expected) != expected:
        raise ValueError("WebTransport payload session_id does not match session")
    state["last_event_type"] = event["type"]
    state["disconnected"] = True
    await _send_webtransport_payload(
        env, {"channel_message": event}, None, {"session_id": expected}
    )


async def _send_webtransport_payload(
    env: Any, ctx: Any, payload: Any, state=None
) -> None:
    if state is None:
        state = getattr(ctx.get("channel"), "state", None)
    send = getattr(env, "send", None)
    if not callable(send):
        return
    shared_state = _webtransport_scope_state(env)
    message = ctx.get("channel_message")
    if type(message) is not dict and not isinstance(message, Mapping):
        message = {}
    session_id = None
    if isinstance(state, dict):
        session_id = state.get("session_id")
    session_id = (
        message.get("session_id") or session_id or _webtransport_scope_session_id(env)
    )
    message_type = str(message.get("type") or "")
    if message_type == "webtransport.disconnect":
        if shared_state.get("closed") is True:
            return
        close: dict[str, Any] = {
            "type": "webtransport.close",
            "code": int(message.get("code") or 1000),
        }
        if session_id is not None:
            close["session_id"] = session_id
        metadata = _trace_webtransport_event(
            shared_state,
            direction="send",
            phase="transport.close",
            message=close,
        )
        await _run_webtransport_hooks(
            shared_state, ctx, metadata=metadata, direction="send", message=close
        )
        await send(close)
        shared_state["closed"] = True
        return
    structured_payload = (type(payload) is dict or isinstance(payload, Mapping)) and (
        "bidirectional_streams" in payload
        or "unidirectional_streams" in payload
        or "datagrams" in payload
    )
    if structured_payload:
        raw_queue = state.get("receive_queue") if isinstance(state, dict) else None
        queue = (
            [item for item in raw_queue if isinstance(item, Mapping)]
            if isinstance(raw_queue, (deque, list))
            else []
        )
        if (
            message_type
            in {
                "webtransport.stream.receive",
                "webtransport.datagram.receive",
            }
            and message not in queue
        ):
            queue.append(message)
        if not queue:
            raise ValueError(
                "structured WebTransport payloads require inbound stream.receive or datagram.receive events"
            )
        for item in queue:
            item_type = str(item.get("type") or "")
            validate_webtransport_event_payload(
                event=item_type,
                channel="receive",
                payload={**item, "session_id": session_id},
            )
    session = state.get("webtransport_session") if isinstance(state, dict) else None
    if shared_state.get("accepted") is not True:
        accept: dict[str, Any] = {"type": "webtransport.accept"}
        if session_id is not None:
            accept["session_id"] = session_id
        metadata = _trace_webtransport_event(
            shared_state,
            direction="send",
            phase="transport.accept",
            message=accept,
        )
        await _run_webtransport_hooks(
            shared_state, ctx, metadata=metadata, direction="send", message=accept
        )
        await send(accept)
        shared_state["accepted"] = True
        if isinstance(session, WebTransportSessionState):
            session.advance_event(
                event="webtransport.accept",
                channel="send",
                payload={"session_id": session_id},
            )
    if payload is not None:
        if structured_payload:
            for event in _webtransport_structured_payload_events(
                session_id=session_id,
                inbound=[{**item, "session_id": session_id} for item in queue],
                payload=payload,
            ):
                await emit_stream_event(session, shared_state, ctx, send, event)
            if isinstance(state, dict):
                raw_queue = state.get("receive_queue")
                consumed = min(len(queue), len(raw_queue or ()))
                if isinstance(raw_queue, deque):
                    for _ in range(consumed):
                        raw_queue.popleft()
                elif isinstance(raw_queue, list):
                    del raw_queue[:consumed]
        else:
            event = _bound_control_event(
                session, shared_state, message, session_id, payload
            )
            if event is None:
                event = _webtransport_payload_event(
                    base={**message, "session_id": session_id},
                    payload=payload,
                    ctx=ctx,
                    state=shared_state,
                )
            await emit_stream_event(session, shared_state, ctx, send, event)
    close_after_response = bool(
        shared_state.get("close_after_response") or shared_state.get("disconnected")
    )
    if close_after_response:
        close: dict[str, Any] = {"type": "webtransport.close", "code": 1000}
        disconnect_event = (
            state.get("disconnect_event") if isinstance(state, dict) else None
        )
        if isinstance(disconnect_event, Mapping):
            close["code"] = int(disconnect_event.get("code") or 1000)
        if session_id is not None:
            close["session_id"] = session_id
        if isinstance(session, WebTransportSessionState):
            session.advance_event(
                event="webtransport.close", channel="send", payload=close
            )
        metadata = _trace_webtransport_event(
            shared_state,
            direction="send",
            phase="transport.close",
            message=close,
        )
        await _run_webtransport_hooks(
            shared_state, ctx, metadata=metadata, direction="send", message=close
        )
        await send(close)
        shared_state["closed"] = True


async def send_transport_via_channel(env: Any, ctx: Any) -> None:
    scope = getattr(env, "scope", {}) or {}
    scope_type = projected_scope_type(scope, "http")
    if scope_type in {"websocket", "webtransport"}:
        channel = ctx.get("channel")
        state = getattr(channel, "state", None) if channel is not None else None
        if isinstance(state, dict) and state.get("transport_sent") is True:
            temp = getattr(ctx, "temp", None)
            if isinstance(temp, dict):
                temp.setdefault("egress", {})["response_sent"] = True
            return
        temp = getattr(ctx, "temp", None)
        egress = temp.get("egress") if isinstance(temp, dict) else None
        transport = (
            egress.get("transport_response") if isinstance(egress, dict) else None
        )
        if isinstance(egress, dict) and "channel_payload" in egress:
            payload = egress["channel_payload"]
        else:
            payload = transport.get("body") if isinstance(transport, Mapping) else None
            if payload is None:
                payload = getattr(ctx, "result", None)
        if scope_type == "webtransport":
            if _is_receive_only_webtransport_stream(ctx):
                _validate_receive_only_webtransport_output(payload)
                if payload is None:
                    if isinstance(state, dict):
                        state["egress_disposition"] = "suppressed_receive_only"
                        state["emitted"] = False
                    if isinstance(egress, dict):
                        egress["response_suppressed"] = True
                        egress["suppression_reason"] = "receive_only_stream"
                    return
            stream = ctx.get("_record_stream")
            if stream is not None:
                if payload is not None:
                    await stream.send(payload)
            else:
                await _send_webtransport_payload(env, ctx, payload, state)
        elif (stream := ctx.get("_record_stream")) is not None:
            if payload is not None:
                await stream.send(payload)
        else:
            await _send_session_payload(
                env,
                payload,
                accept_type="websocket.accept",
                send_type="websocket.send",
                close_type="websocket.close",
            )
        if isinstance(state, dict):
            state["transport_sent"] = True
            state["emitted"] = payload is not None
        if isinstance(egress, dict):
            egress["response_sent"] = True
        return
    from tigrbl_atoms.atoms.egress.asgi_send import _send_transport_response

    await _send_transport_response(env, ctx)
