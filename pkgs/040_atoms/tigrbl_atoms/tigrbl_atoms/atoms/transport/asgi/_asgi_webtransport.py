from __future__ import annotations

from collections import deque
import inspect
from typing import Any, Mapping

from tigrbl_core._spec.hook_spec import HookSpec
from ..webtransport_reader import DecodedRecordEvent, WebTransportReader
from tigrbl_atoms.atoms.transport.asgi_channel import (
    message_payload as _message_payload,
    payload_size as _webtransport_payload_size,
    webtransport_scope_session_id,
    webtransport_scope_state,
)
from tigrbl_atoms.atoms.session.channel_taxonomy import (
    select_webtransport_hooks,
    webtransport_event_metadata as _webtransport_event_metadata,
)
from tigrbl_atoms.atoms.ingress.identity import (
    stream_correlation_id,
    webtransport_lane_identity,
)
from tigrbl_atoms.atoms.session.webtransport_events import (
    validate_webtransport_event_payload,
)
from tigrbl_atoms.atoms.transport.asgi_channel import STREAM_TERMINATION_EVENTS
from tigrbl_atoms.runtime_channel import WebTransportSessionState
from tigrbl_typing.channel import OpChannel


def project_payload(session, kind, channel, payload):
    """Reuse only validated stream metadata. Every event still advances the lane."""
    framing = payload.get("framing")
    stable = (
        session is not None
        and (
            (kind == "webtransport.stream.receive" and channel == "receive")
            or (kind == "webtransport.stream.send" and channel == "send")
        )
        and type(framing) is str
        and type(payload.get("stream_direction")) is str
        and type(payload.get("stream_initiator", "client")) is str
        and type(payload.get("stream_id")) in (str, int)
        and payload["stream_id"] != ""
        and type(payload.get("more")) is bool
        and "datagram_id" not in payload
        and "lane_id" not in payload
        and "stream_ordinal" not in payload
        and "stream_id_width" not in payload
    )
    if stable:
        stream_id = str(payload["stream_id"])
        lane = session.streams.get(stream_id)
        cached = lane.stream_projection if lane is not None else None
        if (
            cached is not None
            and framing == cached[0]
            and payload.get("stream_direction") == lane.stream_direction
            and payload.get("stream_initiator", "client") == lane.stream_initiator
            and lane.stream_direction
            in (
                "bidi",
                "client_to_server" if channel == "receive" else "server_to_client",
            )
        ):
            session._validate_session_id(payload)
            session.advance_stream(lane, kind, channel, payload)
            return cached[1].copy()
    projection = validate_webtransport_event_payload(
        event=kind, channel=channel, payload=payload
    )
    if session is not None:
        session.advance_event(
            event=kind, channel=channel, payload=payload, projection=projection
        )
        if stable:
            session.streams[stream_id].stream_projection = (framing, projection.copy())
    return projection


def _webtransport_scope_state(env: Any) -> dict[str, Any]:
    scope = getattr(env, "scope", None)
    return webtransport_scope_state(scope) if isinstance(scope, dict) else {}


def _webtransport_scope_session_id(env: Any) -> Any:
    scope = getattr(env, "scope", None)
    return webtransport_scope_session_id(scope) if isinstance(scope, Mapping) else None


def _enrich_webtransport_message(
    env: Any, message: Mapping[str, Any]
) -> dict[str, Any]:
    enriched = message if isinstance(message, DecodedRecordEvent) else dict(message)
    if enriched.get("session_id") is None:
        session_id = _webtransport_scope_session_id(env)
        if session_id is not None:
            enriched["session_id"] = session_id
    return enriched


def bind_webtransport_events(env, seed):
    """Freeze the application/router hook set for this session only."""
    state = _webtransport_scope_state(env)
    hooks = _iter_webtransport_hooks(seed)
    state["_bound_hooks"] = hooks or tuple(state.get("hooks") or ())
    if state["_bound_hooks"]:
        state["_hook_routes"] = {}
    app = seed["app"]
    state["_trace_events"] = bool(
        state.get("trace_events")
        or getattr(app, "trace_transport_events", False)
        or isinstance(state.get("trace"), list)
        or getattr(app, "trace_sink", None) is not None
        or getattr(app, "trace_atoms", False)
    )
    state["_observe_events"] = bool(state["_trace_events"] or state["_bound_hooks"])


def _trace_webtransport_event(
    shared_state: dict[str, Any],
    *,
    direction: str,
    phase: str,
    message: Mapping[str, Any],
    projection: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    tracing = shared_state.get("_trace_events", True)
    if not tracing and not shared_state.get("_bound_hooks"):
        return {}
    metadata = _webtransport_event_metadata(
        direction=direction, message=message, projection=projection
    )
    if not tracing:
        return metadata
    trace = shared_state.setdefault("trace", [])
    if not isinstance(trace, list):
        trace = []
        shared_state["trace"] = trace
    entry: dict[str, Any] = {
        "direction": direction,
        "phase": phase,
        "type": message.get("type"),
    }
    entry.update({key: value for key, value in metadata.items() if value is not None})
    for key in (
        "session_id",
        "stream_id",
        "stream_direction",
        "datagram_id",
        "framing",
        "more",
        "code",
    ):
        if message.get(key) is not None:
            entry[key] = message.get(key)
    payload_size = _webtransport_payload_size(message)
    if payload_size is not None:
        entry["payload_bytes"] = payload_size
    for key, value in shared_state.get("identity", {}).items():
        if key not in {"stream_id", "stream_correlation_id", "datagram_id"}:
            entry.setdefault(key, value)
    if "stream_id" in entry and "correlation_id" in entry:
        stream_correlations = shared_state.setdefault("stream_correlations", {})
        entry["stream_correlation_id"] = stream_correlation_id(
            stream_correlations, entry["stream_id"]
        )
    trace.append(entry)
    return metadata


def _iter_webtransport_hooks(ctx: Any) -> tuple[HookSpec, ...]:
    hooks: list[HookSpec] = []
    seen: set[int] = set()
    getter = getattr(ctx, "get", None)
    previous = None
    for owner_key in ("app", "router"):
        owner = getter(owner_key) if callable(getter) else None
        if owner is None:
            owner = getattr(ctx, owner_key, None)
        if owner is None or owner is previous:
            continue
        previous = owner
        for item in _iter_hook_candidates(getattr(owner, "hooks", ())):
            if id(item) in seen:
                continue
            if isinstance(item, HookSpec):
                hooks.append(item)
                seen.add(id(item))
            elif isinstance(item, Mapping):
                hook = HookSpec(**item)
                hooks.append(hook)
                seen.add(id(item))
    if len(hooks) > 1:
        hooks.sort(key=lambda hook: int(getattr(hook, "order", 0)))
    return tuple(hooks)


def _iter_hook_candidates(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, Mapping):
        return tuple(value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(value)
    data = getattr(value, "__dict__", None)
    if isinstance(data, Mapping):
        return tuple(data.values())
    return ()


async def _call_webtransport_hook(hook: HookSpec, ctx: Any) -> None:
    fn = hook.fn
    try:
        result = fn(ctx=ctx)
    except TypeError as first_exc:
        try:
            result = fn(ctx)
        except TypeError:
            try:
                result = fn(None, ctx)
            except TypeError:
                raise first_exc
    if inspect.isawaitable(result):
        await result


def _webtransport_context_payload(
    *,
    message: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "session_id": message.get("session_id"),
        "stream_id": message.get("stream_id"),
        "stream_direction": message.get("stream_direction"),
        "datagram_id": message.get("datagram_id"),
        "framing": message.get("framing"),
        "lane": metadata.get("lane"),
        "family": metadata.get("family"),
        "exchange": metadata.get("exchange"),
        "event_type": message.get("type"),
        "subevent": metadata.get("subevent"),
        "event": dict(message),
    }


async def _run_webtransport_hooks(
    shared_state: dict[str, Any],
    ctx: Any,
    *,
    direction: str,
    message: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> None:
    hook_specs = shared_state.get("_bound_hooks")
    if hook_specs is None:
        hook_specs = _iter_webtransport_hooks(ctx)
        if hook_specs:
            shared_state["hooks"] = hook_specs
        elif isinstance(shared_state.get("hooks"), tuple):
            hook_specs = shared_state["hooks"]
    if not hook_specs:
        return
    routes = shared_state.get("_hook_routes")
    if routes is None:
        hooks = select_webtransport_hooks(
            hook_specs, direction=direction, metadata=metadata
        )
    else:
        key = (
            direction,
            metadata.get("subevent"),
            metadata.get("family"),
            metadata.get("exchange"),
            str(metadata.get("framing")),
        )
        hooks = routes.get(key)
        if hooks is None:
            hooks = select_webtransport_hooks(
                hook_specs, direction=direction, metadata=metadata
            )
            routes[key] = hooks
    if not hooks:
        return
    hook_trace = shared_state.setdefault("hook_trace", [])
    if not isinstance(hook_trace, list):
        hook_trace = []
        shared_state["hook_trace"] = hook_trace
    webtransport_ctx = _webtransport_context_payload(message=message, metadata=metadata)
    ctx["webtransport"] = webtransport_ctx
    ctx["webtransport_hook_trace"] = hook_trace
    for hook in hooks:
        await _call_webtransport_hook(hook, ctx)
        hook_trace.append(
            {
                "hook": hook.name or getattr(hook.fn, "__name__", repr(hook.fn)),
                "phase": str(getattr(hook.phase, "value", hook.phase)),
                "session_id": message.get("session_id"),
                "stream_id": message.get("stream_id"),
                "datagram_id": message.get("datagram_id"),
                "stream_direction": message.get("stream_direction"),
                "lane": metadata.get("lane"),
                "family": metadata.get("family"),
                "exchange": metadata.get("exchange"),
                "event_type": message.get("type"),
                "subevent": metadata.get("subevent"),
                "framing": message.get("framing"),
            }
        )


def _session_for(shared_state, session_id):
    session = shared_state.get("session")
    if isinstance(session, WebTransportSessionState):
        if session.session_id != str(session_id):
            raise ValueError("WebTransport payload session_id does not match session")
    else:
        session = shared_state["session"] = WebTransportSessionState(
            session_id=str(session_id)
        )
    return session


def _connect_identity(env, message, identity):
    scope = env.scope
    if (
        message.get("session_id") is not None
        and _webtransport_scope_session_id(env) is None
        and "tigr.transport_identity" not in (scope.get("extensions") or {})
    ):
        scope["session_id"] = message["session_id"]
        identity = dict(identity, transport_session_id=str(message["session_id"]))
        scope["state"]["_tigrbl_transport_identity"] = identity.copy()
    return identity


def register_connect(env, shared_state, event):
    """Initialize an unobserved session before allocating any operation state."""
    message = _enrich_webtransport_message(env, event)
    scope = env.scope
    state = scope["state"]
    identity = _connect_identity(env, message, state["_tigrbl_transport_identity"])
    shared_state["identity"] = webtransport_lane_identity(scope, message, identity)
    shared_state["stream_correlations"] = state.setdefault(
        "_tigrbl_stream_correlations", {}
    )
    if message.get("session_id") is not None:
        _session_for(shared_state, message["session_id"])
    shared_state["last_event_type"] = "webtransport.connect"
    shared_state["connected"] = True


async def _receive_webtransport_session_messages(
    env: Any,
    channel: OpChannel,
    ctx: Any,
) -> None:
    receive = getattr(env, "receive", None)
    if not callable(receive):
        return

    state = channel.state
    shared_state = _webtransport_scope_state(env)
    queue: deque[Mapping[str, Any]] = deque()
    session: WebTransportSessionState | None = None

    session_plan = shared_state.get("session_plan")
    if session_plan is None:
        # Direct channel consumers only need a reader. The kernel supplies
        # the session continuation when driving an application.
        session_plan = shared_state.setdefault("reader", WebTransportReader())

    def _ensure_session(message: Mapping[str, Any]) -> WebTransportSessionState | None:
        nonlocal session
        session_id = message.get("session_id") or _webtransport_scope_session_id(env)
        if session_id is None:
            return session
        state.setdefault("session_id", session_id)
        session = _session_for(shared_state, session_id)
        if shared_state.get("connected"):
            state["connected"] = True
        state["webtransport_session"] = session
        return session

    async def _record_payload_message(message: Mapping[str, Any]) -> None:
        message = _enrich_webtransport_message(env, message)
        state["last_event"] = message
        message_type = str(message.get("type") or "")
        shared_state["last_event_type"] = message_type
        identity = ctx.get("temp", {}).get("identity")
        if identity:
            scope = getattr(env, "scope", {})
            if message_type == "webtransport.connect":
                identity = _connect_identity(env, message, identity)
            projected_identity = webtransport_lane_identity(scope, message, identity)
            shared_state["stream_correlations"] = scope["state"].setdefault(
                "_tigrbl_stream_correlations", {}
            )
            ctx["temp"]["identity"] = projected_identity
            shared_state["identity"] = projected_identity
            state["identity"] = projected_identity
        if message_type.startswith("webtransport.message"):
            raise ValueError("WebTransport message is not a native transport lane")
        current_session = _ensure_session(message)
        projection = None
        if message_type in {
            "webtransport.stream.receive",
            "webtransport.datagram.receive",
        }:
            payload = message
            if not isinstance(message, dict) or message.get("session_id") != state.get(
                "session_id"
            ):
                payload = {**message, "session_id": state.get("session_id")}
            projection = project_payload(
                current_session, message_type, "receive", payload
            )
        metadata = (
            _trace_webtransport_event(
                shared_state,
                direction="receive",
                phase="ctx.channel_message",
                message=message,
                projection=projection,
            )
            if shared_state.get("_observe_events", True)
            else {}
        )
        if message_type in STREAM_TERMINATION_EVENTS:
            stream_id = message.get("stream_id")
            if stream_id is not None:
                await session_plan.terminate_stream(env.scope, str(stream_id))
            await _run_webtransport_hooks(
                shared_state,
                ctx,
                metadata=metadata,
                direction="receive",
                message=message,
            )
            return
        if message_type == "webtransport.connect":
            state["connected"] = True
            shared_state["connected"] = True
            await _run_webtransport_hooks(
                shared_state,
                ctx,
                metadata=metadata,
                direction="receive",
                message=message,
            )
            return
        if projection is not None:
            state["event_projection"] = dict(projection)
            ctx["channel_event_projection"] = projection
            queue.append(message)
            for key in (
                "session_id",
                "stream_id",
                "stream_direction",
                "datagram_id",
                "framing",
            ):
                if message.get(key) is not None:
                    state[key] = message.get(key)
            if "body" not in ctx:
                ctx["body"] = _message_payload(message)
            ctx["channel_message"] = message
            if not shared_state.get("_observe_events", True):
                return
            await _run_webtransport_hooks(
                shared_state,
                ctx,
                metadata=metadata,
                direction="receive",
                message=message,
            )
            return
        if message_type == "webtransport.disconnect":
            state["disconnected"] = True
            shared_state["disconnected"] = True
            state["disconnect_event"] = message
            if "channel_message" not in ctx:
                ctx["channel_message"] = message
            if not shared_state.get("_observe_events", True):
                return
            await _run_webtransport_hooks(
                shared_state,
                ctx,
                metadata=metadata,
                direction="receive",
                message=message,
            )
            return
        ctx["channel_message"] = message

    prepared = ctx.pop("_stream_event", None)
    if prepared is not None:
        await _record_payload_message(prepared)
    else:
        await session_plan.receive_unit(
            receive,
            _record_payload_message,
            eager_drain=shared_state.get("eager_drain") is True,
            initial_event=ctx.pop("_initial_event", None),
        )

    state["receive_queue"] = queue
