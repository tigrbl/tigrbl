"""Expose registered inner operation dispatch as executable graph edges."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace


@dataclass(frozen=True, slots=True)
class InnerCall:
    protocol: str
    path: str
    method: str
    operation: int
    session: str
    adapter: str
    phases: str


def inner_dispatch_roots(kernel, app, plan):
    """Resolve candidate methods against each session's own router."""
    roots = {}
    calls = []
    issues = []
    # Session plans link a carrier once, then select operations by their
    # declared RPC keys. Preserve that index, including aliases and policy.
    for protocol, bucket in plan.proto_indices.items():
        for path, methods in bucket.get("rpc_methods", {}).items():
            label = f"inner:{protocol}:{path}"
            session = f"{label}:session"
            entry, handler = plan.source_sessions.get((protocol, path), (None, None))
            if not callable(entry) or not callable(handler):
                issues.append((protocol, path, "missing linked session carrier"))
                continue
            roots[session] = entry
            for method, row in methods.items():
                index = row.get("meta_index")
                if (type(index) is not int or not 0 <= index < len(plan.opmeta)
                        or index not in plan.phase_chains):
                    issues.append((protocol, path, f"{method} has no linked operation"))
                    continue
                adapter = f"{label}:method:{method}"
                phases = f"operation:{index}:inner-phases"
                roots[adapter] = handler
                roots[phases] = plan.phase_chains[index]
                calls.append(InnerCall(protocol, path, method, index, session, adapter, phases))
    if calls or issues:
        return roots, tuple(calls), tuple(issues)

    operations = {
        (id(meta.model), meta.alias): index for index, meta in enumerate(plan.opmeta)
    }
    sessions = {}
    for route in getattr(app, "websocket_routes", ()):
        handler = route.handler
        router = getattr(handler, "__tigrbl_inner_rpc_router__", None)
        if router is None:
            continue
        scope = (route.protocol, route.path_template)
        if scope in sessions:
            if sessions[scope] is not handler:
                issues.append((*scope, "multiple inner dispatchers registered for this path"))
            continue
        sessions[scope] = handler
        label = f"inner:{route.protocol}:{route.path_template}"
        session = f"{label}:session"
        roots[session] = handler
        tables = getattr(router, "tables", None)
        if not isinstance(tables, Mapping):
            issues.append((*scope, "cannot enumerate the router's table namespace"))
            continue
        names = dict.fromkeys(
            name for name in (*tables, *(model.__name__ for model in tables.values() if isinstance(model, type)))
            if isinstance(name, str) and name and "." not in name
        )
        by_class_name = {}
        for candidate in tables.values():
            if isinstance(candidate, type):
                by_class_name.setdefault(candidate.__name__, candidate)
        for name in names:
            model = tables.get(name)
            if not isinstance(model, type):
                model = by_class_name.get(name)
            if not isinstance(model, type):
                continue
            namespace = getattr(model, "rpc", None)
            if namespace is None:
                continue
            if type(namespace) is not SimpleNamespace:
                issues.append((*scope, f"cannot enumerate the RPC namespace for {name}"))
                continue
            for alias, adapter in vars(namespace).items():
                if not callable(adapter):
                    continue
                method = f"{name}.{alias}"
                operation = operations.get((id(model), alias))
                if operation is None:
                    issues.append((*scope, f"{method} has no kernel operation entry"))
                    continue
                phase_root = f"operation:{operation}:inner-phases"
                if phase_root not in roots:
                    roots[phase_root] = kernel._build_op(model, alias)
                adapter_root = f"{label}:method:{method}"
                roots[adapter_root] = adapter
                calls.append(InnerCall(*scope, method, operation, session, adapter_root, phase_root))
    return roots, tuple(calls), tuple(issues)
