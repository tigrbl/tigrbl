"""Pure ASGI selectors shared by packed and channel ingress."""

from collections.abc import Mapping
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


def project_scope(env, factory):
    """Populate invocation fields while preserving ASGI scope and I/O identity."""
    scope = getattr(env, "scope", None)
    if scope is None:
        scope = {}
    scope_dict = scope if isinstance(scope, Mapping) else {}
    method = str(scope_dict.get("method") or "").upper()
    path = str(scope_dict.get("path") or "")
    scope_type = projected_scope_type(scope_dict)
    scheme = str(scope_dict.get("scheme") or "").lower()
    protocol, selector, is_channel = _binding_selector(scope_type, scheme, method, path)
    path_params = scope_dict.get("path_params")
    if not isinstance(path_params, dict):
        path_params = dict(path_params) if isinstance(path_params, Mapping) else None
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
