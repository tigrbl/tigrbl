from __future__ import annotations

from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type

from typing import Any

from tigrbl_atoms.atoms.transport.asgi_channel import (
    complete_channel_state as _complete_channel_state,
)
from tigrbl_atoms.atoms.transport.completion_fence import (
    HttpCompletion,
    finish_http_completion,
)


from ._asgi_scope import build_asgi_channel
from ._asgi_send import send_transport_via_channel


def channel_senders():
    from tigrbl_atoms.atoms.egress.asgi_send import _send_json

    return _send_json, send_transport_via_channel


async def complete_channel(
    env: Any, ctx: Any, *, http_completion: HttpCompletion | None = None, scope_type: str | None = None
) -> None:
    scope = getattr(env, "scope", {}) or {}
    channel = ctx.get("channel")
    if http_completion is not None or (scope_type or projected_scope_type(scope)) == "http":
        if http_completion is None:
            return
        await finish_http_completion(scope, ctx, http_completion)
        return

    if channel is None:
        channel = build_asgi_channel(env)
        ctx["channel"] = channel
    if isinstance(getattr(channel, "state", None), dict):
        _complete_channel_state(channel.state)
    ctx["transport_completed"] = True
    ctx["current_phase"] = "POST_EMIT"
