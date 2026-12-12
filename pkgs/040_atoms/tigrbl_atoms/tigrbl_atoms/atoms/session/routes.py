"""Negotiate a linked session and release its stream factories on exit."""

from tigrbl_atoms.protocol_scope import scope_type

from .stream_factory import StreamFactories


async def dispatch_session(plans, app, scope, receive, send):
    family = scope_type(scope)
    if family not in ("websocket", "webtransport"):
        return await app(scope, receive, send)
    ws = family == "websocket"
    key = (scope.get("scheme", "ws") if ws else family, scope["path"])
    routes = plans.get(key)
    if routes is None:
        return await app(scope, receive, send)
    wt = scope.get("ext", {}).get("webtransport", {})
    offers = scope.get("subprotocols", ()) if ws else wt.get("offered_protocols", ())
    try:
        token = routes.select_token(offers)
        if not ws and token != wt.get("selected_protocol"):
            raise ValueError("server did not confirm negotiation")
    except ValueError:
        await send({"type": family + ".close", "code": 1008 if ws else 1})
        return
    plan = routes.plans[token]
    factories = StreamFactories(plan)
    state = {
        **scope.get("state", {}),
        "tigrbl.protocol": plan,
        "tigrbl.factories": factories,
        "tigrbl.selected_protocol": token,
    }

    async def checked_send(event):
        if ws and event.get("type") == "websocket.accept":
            if event.get("subprotocol") not in (None, token):
                raise ValueError("conflicting subprotocol selection")
            if token is not None:
                event = {**event, "subprotocol": token}
        await send(event)

    try:
        await app({**scope, "state": state}, receive, checked_send)
    finally:
        factories.close()
