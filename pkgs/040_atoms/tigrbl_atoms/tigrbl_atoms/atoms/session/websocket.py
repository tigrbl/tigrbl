from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from inspect import isawaitable
from typing import Any, Callable

from tigrbl_typing.channel import OpChannel
from ..transport.bound_stream import WebSocketStreams


@dataclass(frozen=True, slots=True)
class WebSocketSession:
    """Adapt a socket callback to a runtime operation handler."""

    endpoint: Callable[..., Any]

    def __post_init__(self) -> None:
        if not callable(self.endpoint):
            raise TypeError("WebSocketSession requires a callable endpoint")

    def validate_bindings(self, op):
        from tigrbl_core._spec.binding_spec import WsBindingSpec

        if len(op.bindings) != 1 or not isinstance(op.bindings[0], WsBindingSpec):
            raise ValueError(
                f"WebSocket session {op.alias!r} requires one WsBindingSpec"
            )
        binding = op.bindings[0]
        if getattr(binding, "record", None) is not None:
            raise ValueError("use an operation handler for a WebSocket RecordSpec")
        if not binding.path.startswith("/"):
            raise ValueError(
                f"WebSocket session {op.alias!r} requires an absolute path"
            )
        if op.exchange != binding.exchange:
            raise ValueError(
                f"WebSocket session {op.alias!r} requires matching exchanges"
            )

    async def __call__(self, ctx: Any) -> None:

        channel = ctx.get("channel")
        if channel is None:
            raise RuntimeError("websocket session requires channel context")
        websocket = WebSocket(channel, scope=ctx.get("scope"))
        ctx["websocket"] = websocket
        result = self.endpoint(websocket)
        if isawaitable(result):
            result = await result
        if result is not None:
            ctx.result = result
            temp = ctx.get("temp")
            if isinstance(temp, dict):
                temp.setdefault("egress", {})["result"] = result


class WebSocket(WebSocketStreams):
    def __init__(self, channel: OpChannel, *, scope=None) -> None:
        self.scope = scope if scope is not None else {}
        self.path_params = dict(getattr(channel, "path_params", {}) or {})
        self.accepted = False
        self.closed = False
        self._channel = channel

    def _state(self) -> dict[str, Any]:
        state = getattr(self._channel, "state", None)
        if not isinstance(state, dict):
            state = {}
            self._channel.state = state
        return state

    async def accept(self, subprotocol: str | None = None) -> None:
        if callable(self._channel.send):
            message = {"type": "websocket.accept"}
            if subprotocol is not None:
                message["subprotocol"] = subprotocol
            await self._channel.send(message)
        self.accepted = True
        state = self._state()
        state["accepted"] = True
        state["selected_subprotocol"] = subprotocol
        state["transport_sent"] = True

    async def receive(self) -> dict[str, Any]:
        state = self._state()
        queue = state.get("receive_queue")
        if isinstance(queue, deque) and queue:
            message = queue.popleft()
        elif isinstance(queue, list) and queue:
            message = queue.pop(0)
        elif callable(self._channel.receive):
            message = await self._channel.receive()
        else:
            message = {"type": "websocket.disconnect", "code": 1006}
        state["last_event"] = message
        if message.get("type") == "websocket.disconnect":
            self.closed = True
            state["disconnected"] = True
        return message

    async def receive_text(self) -> str:
        message = await self.receive()
        if message.get("type") == "websocket.disconnect":
            raise RuntimeError("websocket disconnected")
        return str(message.get("text") or "")

    async def send_text(self, data: str) -> None:
        if callable(self._channel.send):
            await self._channel.send({"type": "websocket.send", "text": data})
        state = self._state()
        state["emitted"] = True
        state["transport_sent"] = True

    async def send_bytes(self, data: bytes) -> None:
        if callable(self._channel.send):
            await self._channel.send({"type": "websocket.send", "bytes": bytes(data)})
        state = self._state()
        state["emitted"] = True
        state["transport_sent"] = True

    async def close(self, code: int = 1000) -> None:
        if callable(self._channel.send):
            await self._channel.send({"type": "websocket.close", "code": code})
        self.closed = True
        state = self._state()
        state["closed"] = True
        state["disconnected"] = True
        state["transport_sent"] = True
