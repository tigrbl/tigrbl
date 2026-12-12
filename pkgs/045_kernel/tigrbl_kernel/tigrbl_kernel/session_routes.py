"""Opt-in ASGI session adapter for compiled literal WS and WT bindings."""

from types import MappingProxyType

from .application_protocol import link_session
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


class SessionRoutes:
    """Attach the selected plan before delegating to the operation application.

    The carrier still owns connection events. The downstream app must accept
    or deny according to its authorization policy. Selected plans are isolated
    per session and the server sees only prelinked pure token selectors.
    """

    def __init__(self, app, bindings, capabilities):
        self.app = app
        plans = {}
        for binding in bindings:
            key = (binding.proto, binding.path)
            if key in plans:
                raise ValueError(f"ambiguous session binding {key}")
            if "{" in binding.path:
                raise ValueError("literal connection paths required")
            plans[key] = link_session(binding, capabilities)
        self.plans = MappingProxyType(plans)
        self.webtransport_protocol_routes = MappingProxyType(
            {
                path: plan.select_token
                for (proto, path), plan in plans.items()
                if proto == "webtransport"
            }
        )

    async def __call__(self, scope, receive, send):
        return await dispatch_session(self.plans, self.app, scope, receive, send)
