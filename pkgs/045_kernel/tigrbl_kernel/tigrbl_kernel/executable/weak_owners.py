"""Recover module-owned storage omitted by name-based function discovery."""

from collections import defaultdict, deque
from dataclasses import replace
import sys
from types import FunctionType, ModuleType
from weakref import ReferenceType

from .graph import _capture, _instance_state
from .reachability import Reachability


def _storage(value):
    """Only edges that the startup allocator can restore. Never follow a
    weak target, dynamic attribute, arbitrary iterator or resource snapshot.
    """
    cls = type(value)
    if cls is dict:
        yield from value.keys()
        yield from value.values()
    elif cls in (list, tuple, deque, set, frozenset):
        yield from value
    elif not issubclass(cls, (type, FunctionType, ModuleType, ReferenceType)):
        module = type.__getattribute__(cls, "__module__")
        if type(module) is not str or module.partition(".")[0] in sys.stdlib_module_names:
            return
        if any("__tgpkhot_startup__" in type.__getattribute__(base, "__dict__")
               for base in type.__getattribute__(cls, "__mro__")):
            return
        _, fields = _instance_state(value, cls)
        for _, item in fields:
            yield item


def _namespaces(graph, live, targets):
    # A defining module can own a class without supplying any live functions.
    # Accept that namespace only after checking the actual exported identity.
    for i in live.strong:
        node = graph.nodes[i]
        if node.kind == "function":
            ns = node.value.__globals__
            name = ns.get("__name__")
            owner = sys.modules.get(name) if type(name) is str else None
            if type(owner) is ModuleType and vars(owner) is ns:
                yield name, ns
    for i in targets:
        obj = graph.nodes[i].value
        if issubclass(type(obj), type):
            name = type.__getattribute__(obj, "__module__")
            key = type.__getattribute__(obj, "__name__")
        elif type(obj) is FunctionType:
            name, key = obj.__module__, obj.__name__
        else:
            continue
        module = sys.modules.get(name) if type(name) is str else None
        if type(module) is ModuleType and vars(module).get(key) is obj:
            yield name, vars(module)


def link_namespace_owners(graph, max_nodes):
    if not any(node.kind == "weakref" for node in graph.nodes):
        return graph
    live = Reachability(graph)
    targets = sorted(live.weak - live.strong)
    if not targets:
        return graph
    namespaces = {name: ns for name, ns in _namespaces(graph, live, targets)
                  if name.partition(".")[0] not in sys.stdlib_module_names}
    # Scan outside the captured closure without adding unrelated globals to
    # it. A shared carrier can be bound under multiple names and in cycles.
    fields = defaultdict(list)
    pending = []
    boundaries = {id(graph.nodes[i].value) for i in live.strong}
    boundaries.update(id(vars(m)) for m in tuple(sys.modules.values()) if type(m) is ModuleType)
    boundaries.add(id(sys.modules))
    for name, ns in sorted(namespaces.items()):
        for key, obj in tuple(ns.items()):
            if type(key) is str and key.isidentifier() and not key.startswith("__") and id(obj) not in boundaries:
                fields[id(obj)].append((name, key))
                pending.append(obj)
    parents = defaultdict(set)
    visited = set()
    for obj in pending:
        identity = id(obj)
        if identity in visited:
            continue
        visited.add(identity)
        for child in _storage(obj):
            if id(child) not in boundaries:
                parents[id(child)].add(identity)
                if id(child) not in visited:
                    pending.append(child)
    bindings = []
    roots = {}
    for index in targets:
        queue = [id(graph.nodes[index].value)]
        seen = set()
        for identity in queue:
            if identity in seen:
                continue
            seen.add(identity)
            for name, key in fields.get(identity, ()):
                roots[name, key] = namespaces[name][key]
                bindings.append((index, name, key))
            queue.extend(parents.get(identity, ()))
    if not roots:
        return graph
    carriers, nodes = _capture(roots, max_nodes, include_native_state=True, existing=graph.nodes)
    return replace(graph, nodes=nodes, weak_bindings=graph.weak_bindings + tuple(
        (i, namespaces[name], key, carriers[name, key]) for i, name, key in sorted(bindings)
    ))
