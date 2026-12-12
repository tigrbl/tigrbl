"""Pure ASGI selectors shared by packed and channel ingress."""

from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type


def binding_selector(scope):
    kind = projected_scope_type(scope)
    scheme = str(scope.get("scheme") or "").lower()
    method = str(scope.get("method") or "").upper()
    path = str(scope.get("path") or "")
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
