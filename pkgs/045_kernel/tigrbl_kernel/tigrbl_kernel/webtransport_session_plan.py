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
            for key in ("_bound_hooks", "_hook_routes", "_trace_events", "_rpc_writer"):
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
            await self.termination.run(
                close_lanes,
                lambda: disconnect_realtime_broker(
                    getattr(app, "__realtime_broker__", None), session_id
                ),
                lambda: disconnect_presentation_hub(
                    getattr(app, "__presentation_hub__", None), session_id
                ),
            )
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
