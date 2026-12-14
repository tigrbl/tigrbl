"""The kernel owns session repetition, cancellation and terminal effects."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from tigrbl_atoms.atoms.transport.webtransport_reader import (
    WebTransportReader,
    MAX_EAGER_DRAIN_EVENTS as MAX_EAGER_DRAIN_EVENTS,
    STREAM_TERMINATION_EVENTS as STREAM_TERMINATION_EVENTS,
)
from tigrbl_atoms.atoms.transport.asgi_channel import (
    disconnect_presentation_hub,
    disconnect_realtime_broker,
    disconnect_realtime_stream,
    webtransport_scope_session_id,
    webtransport_scope_state,
)
from tigrbl_atoms.runtime_channel import WebTransportSessionState

from .session_lifecycle import SessionTermination


@dataclass(slots=True)
class WebTransportSessionPlan(WebTransportReader):
    linked: bool = False
    termination: SessionTermination = field(default_factory=SessionTermination)

    def bind_receive(self, env, receive_unit):
        """Classify a framed event before allocating an operation channel."""
        from tigrbl_atoms.atoms.transport.asgi._asgi_send import (
            close_unobserved_session,
        )

        from tigrbl_atoms.atoms.transport.asgi._asgi_webtransport import (
            register_connect,
        )

        state = webtransport_scope_state(env.scope)
        if state.get("eager_drain") or state.get("_observe_events"):
            return receive_unit

        async def receive():
            event = await self._read(env.receive)
            kind = event.get("type")
            if (
                kind == "webtransport.connect"
                and not state.get("connected")
                and (env.scope.get("state") or {}).get("_tigrbl_transport_identity")
            ):
                register_connect(env, state, event)
                event = await self._read(env.receive)
                kind = event.get("type")
            if kind == "webtransport.disconnect" and state.get("session") is not None:
                await close_unobserved_session(env, state, event)
                return None
            if kind in STREAM_TERMINATION_EVENTS or kind == "webtransport.connect":
                return await receive_unit(initial_event=event)
            return await receive_unit(event)

        return receive

    async def run(
        self,
        scope: dict[str, Any],
        invoke: Callable[[], Awaitable[None]],
        snapshot: Callable[[dict[str, Any]], None],
    ) -> None:
        state = webtransport_scope_state(scope)
        state["session_plan"] = self
        app = scope["app"]

        def close_lanes() -> None:
            for key in (
                "_bound_hooks",
                "_hook_routes",
                "_trace_events",
                "_observe_events",
                "_record_writer",
            ):
                state.pop(key, None)
            self.close()
            session = state.get("session")
            if isinstance(session, WebTransportSessionState):
                session.close()
            state.get("stream_correlations", {}).clear()

        try:
            while not state.get("closed") and not state.get("disconnected"):
                await invoke()
        finally:
            state["closed"] = True
            session = state.get("session")
            session_id = (
                session.session_id
                if isinstance(session, WebTransportSessionState)
                else webtransport_scope_session_id(scope)
            )
            effects = [close_lanes]
            broker = getattr(app, "__realtime_broker__", None)
            hub = getattr(app, "__presentation_hub__", None)
            if broker is not None:
                effects.append(lambda: disconnect_realtime_broker(broker, session_id))
            if hub is not None:
                effects.append(lambda: disconnect_presentation_hub(hub, session_id))
            if len(effects) == 1:
                # Purely local cleanup has no suspension or cancellation point.
                close_lanes()
            else:
                await self.termination.run(*effects)
            if "trace" in state:
                snapshot(state)

    async def terminate_stream(self, scope: dict[str, Any], stream_id: str) -> None:
        if stream_id in self.closed_streams:
            return
        await WebTransportReader.terminate_stream(self, scope, stream_id)
        state = webtransport_scope_state(scope)
        session = state.get("session")
        if not isinstance(session, WebTransportSessionState):
            return

        broker = getattr(scope.get("app"), "__realtime_broker__", None)
        await SessionTermination().run(
            lambda: session.close_stream(stream_id),
            lambda: state.get("stream_correlations", {}).pop(stream_id, None),
            lambda: disconnect_realtime_stream(broker, session.session_id, stream_id),
        )
