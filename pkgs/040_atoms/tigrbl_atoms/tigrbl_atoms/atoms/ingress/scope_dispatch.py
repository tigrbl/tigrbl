"""Pure ASGI selectors shared by packed and channel ingress."""

from collections.abc import Mapping
from types import SimpleNamespace
from . import route as ingress_route
from ..transport.asgi import _asgi_scope
from tigrbl_atoms.packed_inputs import coerce_header_pairs
from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type


def binding_selector(scope):
    kind = projected_scope_type(scope)
    scheme = str(scope.get("scheme") or "").lower()
    method = str(scope.get("method") or "").upper()
    path = str(scope.get("path") or "")
    return _binding_selector(kind, scheme, method, path)


def _binding_selector(kind, scheme, method, path):
    if kind == "http" and method and path:
        return (
            "https.rest" if scheme == "https" else "http.rest",
            f"{method} {path}",
            False,
        )
    if kind in {"websocket", "webtransport"} and path:
        return scheme or kind, path, True
    return "", "", False


def exact_session_program(scope, select):
    if projected_scope_type(scope) != "websocket" or not scope.get("path"):
        return -1
    return select(str(scope.get("scheme") or "ws").lower(), str(scope["path"]))


def project_scope(env, factory, *, scope_type=None):
    """Populate invocation fields while preserving ASGI scope and I/O identity."""
    scope = getattr(env, "scope", None)
    if scope is None:
        scope = {}
    scope_dict = scope if type(scope) is dict or isinstance(scope, Mapping) else {}
    method = str(scope_dict.get("method") or "").upper()
    path = str(scope_dict.get("path") or "")
    if scope_type is None:
        scope_type = projected_scope_type(scope_dict)
    scheme = str(scope_dict.get("scheme") or "").lower()
    protocol, selector, is_channel = _binding_selector(scope_type, scheme, method, path)
    path_params = scope_dict.get("path_params")
    if not isinstance(path_params, dict):
        path_params = (
            dict(path_params)
            if path_params is not None and isinstance(path_params, Mapping)
            else None
        )
    raw_query_string = scope_dict.get("query_string", b"")

    return factory(
        scope_type=scope_type,
        method=method,
        path=path,
        protocol=protocol,
        selector=selector,
        route_protocol=protocol,
        route_selector=selector,
        dispatch_binding_protocol=protocol,
        dispatch_binding_selector=selector,
        dispatch_channel_protocol=protocol if is_channel else "",
        dispatch_channel_selector=selector if is_channel else "",
        content_type="",
        raw_scope=scope,
        raw_receive=getattr(env, "receive", None),
        raw_send=getattr(env, "send", None),
        raw_headers=coerce_header_pairs(scope_dict or None),
        raw_query_string=bytes(raw_query_string)
        if isinstance(raw_query_string, (bytes, bytearray))
        else b"",
        path_params=path_params,
        route_path_params=path_params,
    )


def direct_program(scope, plan, packed, selectors):
    program_id = exact_session_program(
        scope,
        lambda protocol, path: selectors.exact_session(plan, packed, protocol, path),
    )
    programs = getattr(packed, "hot_op_plans", ())
    if not 0 <= program_id < len(programs):
        return None
    program = programs[program_id]
    if callable(getattr(program, "direct_session_runner", None)):
        return program_id, program
    return None


def prepare_exact_scope(services, env, ctx, plan, packed, factory):
    """Project a clean RPC mount once, keeping REST precedence and hook views."""
    scope = env.scope
    if scope.get("method") != "POST" or projected_scope_type(scope) != "http":
        return False
    temp = ctx.get("temp")
    if type(temp) is not dict or temp.keys() - {"identity"} or "channel" in ctx:
        return False
    path = scope.get("path")
    if not path or services.selectors.exact_route(packed, "POST", path) >= 0:
        return False
    hot = project_scope(env, factory, scope_type="http")
    endpoint = ingress_route.resolve_jsonrpc_endpoint_for_path(services, ctx, hot)
    methods = (
        services.selectors.jsonrpc_routes(plan).get(endpoint) if endpoint else None
    )
    if methods is None:
        return False
    from .envelopes import JSONRPC
    hot.endpoint_frame = JSONRPC
    hot.ingress_methods = methods
    hot.dispatch_channel_protocol = str(scope.get("scheme") or "http").lower()
    hot.dispatch_channel_selector = hot.selector
    hot.ingress_endpoint = endpoint
    ctx["scope"] = scope
    ctx["path"] = path
    ctx["method"] = hot.method
    temp["route"] = {}
    temp["dispatch"] = {
        "channel_protocol": hot.dispatch_channel_protocol,
        "channel_selector": hot.selector,
        "path_params": dict(hot.path_params or {}),
        "endpoint": endpoint,
    }
    temp["hot_ctx"] = hot
    snapshot = scope.copy()
    snapshot["headers"] = tuple(scope.get("headers") or ())
    def make_channel(send=hot.raw_send, receive=hot.raw_receive):
        return _asgi_scope.build_asgi_channel(SimpleNamespace(scope=snapshot, send=send, receive=receive))

    hot.channel_factory = make_channel
    return True
