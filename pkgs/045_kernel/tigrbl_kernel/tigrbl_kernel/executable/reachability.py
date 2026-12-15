"""Serving-time object ownership and runtime boundaries, independent of emission."""

from collections import Counter, deque
from dataclasses import dataclass
from functools import lru_cache
import inspect
from pathlib import Path
import sys
import sysconfig
from types import FunctionType, ModuleType

from .ownership import project_receivers
from .liveness import ExecutableLiveness


@lru_cache(maxsize=256)
def _runtime_origin(origin):
    if origin in ("built-in", "frozen"):
        return True
    path = Path(origin).resolve()
    if {"site-packages", "dist-packages"} & set(path.parts):
        return False
    return path.is_relative_to(Path(sysconfig.get_path("stdlib")).resolve())


def host_symbol(value):
    """Only direct, identity-checked symbols of the target standard library."""
    if type(value) is FunctionType:
        module, name = value.__module__, value.__name__
    elif isinstance(value, type):
        module = type.__getattribute__(value, "__module__")
        name = type.__getattribute__(value, "__name__")
    else:
        return None
    if type(module) is not str or module == "builtins" or module.partition(".")[0] not in sys.stdlib_module_names:
        return None
    owner = sys.modules.get(module)
    if type(owner) is not ModuleType or vars(owner).get(name) is not value:
        return None
    spec = vars(owner).get("__spec__")
    origin = getattr(spec, "origin", None)
    if type(origin) is not str or spec.name != module or not _runtime_origin(origin):
        return None
    if type(value) is FunctionType:
        if value.__globals__ is not vars(owner) or value.__qualname__ != name:
            return None
        if not value.__code__.co_filename.startswith("<frozen ") and value.__code__.co_filename != origin:
            return None
    return module, name


@dataclass(frozen=True, slots=True)
class StartupGroup:
    method: str
    fields: tuple[str, ...]
    targets: tuple[int, ...]
    snapshot: str | None = None


def startup_group(graph, index):
    """Read a provider's explicit, synchronous resource declaration passively."""
    node = graph.nodes[index]
    if node.kind != "instance":
        return None
    cls = type(node.value)
    declaration = vars(cls).get("__tgpkhot_startup__")
    if declaration is None:
        return None
    if type(declaration) is not tuple or len(declaration) not in (2, 3):
        raise ValueError("expected (factory name, field names) for __tgpkhot_startup__")
    method, fields = declaration[:2]
    snapshot = declaration[2] if len(declaration) == 3 else None
    if snapshot is not None:
        if type(snapshot) is not str or type(vars(cls).get(snapshot)) is not FunctionType:
            raise ValueError("invalid startup snapshot method")
        if vars(cls)[snapshot].__code__.co_flags & (inspect.CO_COROUTINE | inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR):
            raise ValueError("startup snapshot must be synchronous")
    if (type(method) is not str or not method.isidentifier() or type(fields) is not tuple or not fields
            or not all(type(field) is str and field.isidentifier() for field in fields)
            or len(set(fields)) != len(fields)):
        raise ValueError("invalid __tgpkhot_startup__ declaration")
    factory = inspect.getattr_static(cls, method, None)
    if type(factory) is not FunctionType or factory.__code__.co_flags & (
        inspect.CO_COROUTINE | inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR
    ):
        raise ValueError(f"{method} must be a synchronous resource initializer")
    dictionary = dict(node.references).get("dict")
    if dictionary is None:
        raise ValueError("startup fields require an owned instance dictionary")
    state = graph.nodes[dictionary].value
    if not all(field in state for field in fields):
        raise ValueError("missing declared startup field")
    if all(state[field] is None for field in fields):
        return None
    if any(state[field] is None for field in fields):
        raise ValueError("partially initialized resource group")
    return StartupGroup(method, fields, tuple(id(state[field]) for field in fields), snapshot)


def resource_paths(graph, live):
    """Find addressable descendants of declared startup fields.

    Only traverse stored fields and deterministic positions. No global,
    class, weak, unordered or observed attribute edges prove ownership.
    """
    pending = deque()
    for identity, group in live.groups.items():
        owner = live._ids[identity]
        for name, target in zip(group.fields, group.targets):
            pending.append((owner, live._ids[target], (("attr", name),)))
    seen = set()
    paths = {}
    ambiguous = set()
    wanted = live.weak - live.strong
    while pending and wanted:
        owner, index, path = pending.popleft()
        if index in live.strong or (owner, index) in seen:
            continue
        seen.add((owner, index))
        node = graph.nodes[index]
        if index in wanted:
            if index in paths:
                ambiguous.add(index)
            paths[index] = owner, path
        if node.kind == "instance":
            for key, item in node.references:
                if key == "dict":
                    pending.append((owner, item, path + (("dict", None),)))
                elif key.startswith("slot:"):
                    pending.append((owner, item, path + (("attr", key.split(":", 2)[2]),)))
        elif type(node.value) is dict:
            fields = dict(node.references)
            for label, item in node.references:
                if label.startswith("value:"):
                    key = graph.nodes[fields["key:" + label[6:]]].value
                    if type(key) in (str, int):
                        pending.append((owner, item, path + (("key", key),)))
        elif type(node.value) in (list, tuple, deque):
            for key, item in node.references:
                pending.append((owner, item, path + (("index", int(key)),)))
    return {i: item for i, item in paths.items() if i not in ambiguous}


class Reachability:
    """Compute a conservative closure. Weak edges never establish ownership."""

    def __init__(self, graph):
        self.graph = graph
        self.host = {}
        self.groups = {}
        self.issues = {}
        self.strong = set()
        self.weak = set()
        self.namespace_owners = {}
        self.carrier_owners = {}
        for target, namespace, key, carrier in graph.weak_bindings:
            self.carrier_owners.setdefault(target, []).append((namespace, key, carrier))
        self._cut = {}
        self._owners = {}
        self._dictionary_owners = {}
        self._ids = {id(node.value): i for i, node in enumerate(graph.nodes)}
        self.retention = project_receivers(graph, self._ids, host_symbol)
        self._cut.update(self.retention.cuts)
        self.liveness = ExecutableLiveness(graph)
        self._cut.update(self.liveness.cuts)
        # Retained module dictionaries can own objects that no function
        # loads by name. Never infer ownership from a weak edge alone.
        weak_targets = {child for node in graph.nodes if node.kind == "weakref"
                        for label, child in node.references if label == "weak_target"
                        and graph.nodes[child].value is not None}
        scanned = set()
        queue = deque(graph.roots.values())
        while queue:
            i = queue.popleft()
            if i in self.strong:
                continue
            self.strong.add(i)
            node = graph.nodes[i]
            if node.kind in ("class", "function") and (symbol := host_symbol(node.value)):
                self.host[id(node.value)] = symbol
                continue
            if node.kind == "instance":
                try:
                    group = startup_group(graph, i)
                except ValueError as exc:
                    self.issues[i] = str(exc)
                    group = None
                if group:
                    dictionary = dict(node.references)["dict"]
                    self._dictionary_owners[dictionary] = i
                    self.groups[id(node.value)] = group
                    self._cut[dictionary] = {
                        "value:" + label[4:] for label, key in graph.nodes[dictionary].references
                        if label.startswith("key:") and type(graph.nodes[key].value) is str
                        and graph.nodes[key].value in group.fields
                    }
                    for target in group.targets:
                        if self._owners.setdefault(target, i) != i:
                            self.issues[i] = "resource shared by multiple startup owners"
            if node.kind == "function" and weak_targets:
                ns = node.value.__globals__
                if id(ns) not in scanned:
                    scanned.add(id(ns))
                    name = ns.get("__name__")
                    module = sys.modules.get(name) if type(name) is str else None
                    if (type(module) is ModuleType and vars(module) is ns
                            and name.partition(".")[0] not in sys.stdlib_module_names):
                        for key, obj in tuple(ns.items()):
                            index = self._ids.get(id(obj))
                            if index in weak_targets and type(key) is str and key.isidentifier():
                                self.namespace_owners.setdefault(index, []).append((ns, key))
                                if index in self.weak:
                                    queue.append(index)
            for label, target in node.references:
                if node.kind == "weakref" and label == "weak_target":
                    value = graph.nodes[target].value
                    if (symbol := host_symbol(value)):
                        self.host[id(value)] = symbol
                        queue.append(target)
                    elif target in self.namespace_owners:
                        queue.append(target)
                    for _, _, carrier in self.carrier_owners.get(target, ()):
                        queue.append(carrier)
                    self.weak.add(target)
                    continue
                if node.kind == "function" and label.startswith("observed:"):
                    continue
                if label in self._cut.get(i, ()):
                    continue
                queue.append(target)
        self.resource_paths = resource_paths(graph, self)
        for identity, owner in self._owners.items():
            if self._ids[identity] in self.weak and self._ids[identity] not in self.resource_paths:
                self.issues[owner] = "startup resource has an external weak alias"
            if self._ids[identity] in self.strong:
                self.issues[owner] = "startup resource escapes its owner through a strong alias"
        for i in self.strong:
            for label, target in graph.nodes[i].references:
                owner = self._dictionary_owners.get(target)
                if owner is not None and (owner != i or label != "dict"):
                    self.issues[owner] = "startup owner dictionary has an external alias"

    def index_of(self, value):
        return self._ids.get(id(value))

    def owns(self, value):
        return self.index_of(value) in self.strong

    def report(self):
        return {
            "roots": len(self.graph.roots),
            "behavior": self.retention.report(),
            "liveness": self.liveness.report(),
            "strong_nodes": len(self.strong),
            "outside_strong_closure": len(self.graph.nodes) - len(self.strong),
            "weak_only_targets": len(self.weak - self.strong),
            "weak_namespace_targets": len(self.weak.intersection(self.namespace_owners)),
            "weak_carrier_targets": len(self.strong.intersection(self.carrier_owners)),
            "weak_resource_targets": len(self.resource_paths),
            "runtime_symbols": dict(Counter(module for module, _ in self.host.values())),
            "startup_groups": [
                {"node": self._ids[identity], "method": group.method, "fields": group.fields, "snapshot": group.snapshot}
                for identity, group in self.groups.items()
            ],
            "issues": [{"node": node, "detail": detail} for node, detail in self.issues.items()],
        }
