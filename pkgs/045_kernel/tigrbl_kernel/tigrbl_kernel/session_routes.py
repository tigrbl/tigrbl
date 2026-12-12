"""Opt-in ASGI session adapter for compiled literal WS and WT bindings."""

from types import MappingProxyType

from .application_protocol import link_session
from tigrbl_atoms.atoms.session.routes import dispatch_session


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
