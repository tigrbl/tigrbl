"""Prove closed use of captured method receivers before removing any state."""

from abc import ABCMeta
from collections import defaultdict
from dataclasses import dataclass, field
from types import FunctionType, GetSetDescriptorType
import sys

from .aliases import AliasFlow, lookup
from .heap import RECEIVER, Escape, Paths, join_into
from .namespaces import mutable_namespaces


# Values without finalizers, mutable descendants or weak-reference callbacks.
_SCALARS = (type(None), bool, int, float, complex, bytes, str)


@dataclass
class Retention:
    omitted: dict = field(default_factory=dict)
    cuts: dict = field(default_factory=dict)
    reasons: dict = field(default_factory=dict)
    flows: dict = field(default_factory=dict)
    captured: dict = field(default_factory=dict)
    calls: int = 0
    methods: int = 0
    fields: int = 0

    def report(self):
        return {
            "alias_flow": self.flows,
            "captured_receiver_flow": self.captured,
            "resolved_method_reads": self.calls,
            "omitted_methods": self.methods,
            "omitted_fields": self.fields,
            "retained_receivers": self.reasons,
        }


def _seed(flow, index, state_id, methods, incoming, roots):
    """Trace each captured alias back to the functions capable of reading it."""
    graph = flow.graph
    failures = []
    pending = [(index, RECEIVER, frozenset())]
    seen = set()
    while pending:
        target, paths, parents = pending.pop()
        if target in parents or target != index and target in roots:
            failures.append((target, "cyclic or exposed carrier"))
            continue
        if (target, paths) in seen:
            continue
        seen.add((target, paths))
        if len(seen) > 4096:
            raise Escape("unbounded captured paths")
        for source, name in sorted(incoming[target]):
            node = graph.nodes[source]
            if target == index and source in methods and name == "receiver":
                flow.enqueue(methods[source], (0,), method=True)
            elif node.kind == "function" and name.startswith("global:"):
                join_into(flow.globals[node.value], name[7:], paths)
                flow.enqueue(node.value)
            elif node.kind == "cell" and source not in roots and incoming[source]:
                for parent, label in incoming[source]:
                    if (graph.nodes[parent].kind != "tuple" or not label.isdigit()
                            or parent in roots or not incoming[parent]):
                        failures.append((parent, label))
                        continue
                    for owner, edge in incoming[parent]:
                        fn = graph.nodes[owner]
                        if fn.kind != "function" or edge != "closure":
                            failures.append((owner, edge))
                            continue
                        free = fn.value.__code__.co_freevars[int(label)]
                        join_into(flow.captures[fn.value], free, paths)
                        flow.enqueue(fn.value)
            elif type(node.value) in (tuple, list) and name.isdigit():
                pending.append((source, paths.under("index", int(name)), parents | {target}))
            elif type(node.value) is dict and name.startswith("value:"):
                key_id = dict(node.references)["key:" + name[6:]]
                key = graph.nodes[key_id].value
                if type(key) not in (str, int):
                    failures.append((source, name))
                elif source == state_id:
                    join_into(flow.self_fields, key, paths)
                else:
                    pending.append((source, paths.under("key", key), parents | {target}))
            elif node.kind == "instance" and name == "dict":
                cls = type(node.value)
                # Direct state reads are reliable only for ordinary record types.
                hooks = {"__getattr__", "__getattribute__", "__del__", "__setattr__",
                         "__delattr__", "__tgpkhot_startup__"}
                if (type(cls) not in (type, ABCMeta)
                        or any(hooks.intersection(vars(base)) for base in cls.__mro__ if base is not object)
                        or any(not route or route[0][0] != "key" or type(route[0][1]) is not str
                               or any(route[0][1] in vars(base) for base in cls.__mro__)
                               for route in paths.routes)):
                    failures.append((source, name))
                else:
                    converted = Paths(frozenset((("attr", (source, route[0][1])), *route[1:])
                                                for route in paths.routes))
                    flow.records[source] = node.value
                    implementation = lookup(cls, "__call__")
                    if type(implementation) is FunctionType:
                        flow.enqueue(implementation, ((0, converted),))
                    pending.append((source, converted, parents | {target}))
            else:
                failures.append((source, name))
    flow.carriers = len(seen) - 1
    return [{"node": owner, "kind": graph.nodes[owner].kind, "edge": label}
            for owner, label in failures]


def project_receivers(graph, ids, host_symbol):
    """Close over methods reachable from externally invoked bound roots.

    Shared references require a proven consumer for every alias. Discovery
    hints are observations and do not create aliases.
    """
    plan = Retention()
    if sys.version_info[:2] != (3, 13):
        return plan
    roots = set(graph.roots.values())
    receivers = defaultdict(dict)
    for index in roots:
        node = graph.nodes[index]
        if node.kind == "method":
            refs = dict(node.references)
            receivers[refs["receiver"]][index] = graph.nodes[refs["function"]].value
    # Captured services may have no bound root. Seed their actual consumers,
    # then require the same all-alias proof as for the gateway itself.
    for index, node in enumerate(graph.nodes):
        if node.kind == "instance" and index not in roots:
            receivers.setdefault(index, {})
    candidates = {}
    for index, methods in receivers.items():
        node = graph.nodes[index]
        cls = type(node.value)
        hooks = {"__tgpkhot_startup__", "__slots__", "__getattr__", "__getattribute__",
                 "__setattr__", "__delattr__", "__del__", "__new__"}
        if (node.kind != "instance" or type(cls) is not type or host_symbol(cls)
                or any(type(base) is not type or hooks.intersection(vars(base))
                       for base in cls.__mro__ if base is not object)):
            if methods:
                plan.reasons[index] = "unproven receiver layout or attribute semantics"
            continue
        refs = dict(node.references)
        if "dict" not in refs or graph.nodes[refs["dict"]].kind != "mapping":
            continue
        candidates[index] = (refs["class"], refs["dict"], methods)
    if not candidates:
        return plan
    tracked = {i for k, (c, d, _) in candidates.items() for i in (k, c, d)}
    for class_id, _, _ in candidates.values():
        for base in graph.nodes[class_id].value.__mro__[:-1]:
            tracked.add(ids[id(base)])
            if id(base.__bases__) in ids:
                tracked.add(ids[id(base.__bases__)])
    # Index all potential container predecessors, including non-owning
    # incoming references. Each receiver then visits only its reverse slice.
    tracked.update(i for i, node in enumerate(graph.nodes)
                   if node.kind in {"tuple", "list", "mapping", "cell", "instance"})
    mutable = mutable_namespaces(graph)
    incoming = defaultdict(set)
    for owner, node in enumerate(graph.nodes):
        for label, target in node.references:
            if target in tracked and not (node.kind == "function" and label.startswith("observed:")):
                if (type(node.value) is GetSetDescriptorType and label.endswith(":__objclass__")
                        and node.value.__name__ in ("__dict__", "__weakref__")
                        and node.value.__objclass__ is graph.nodes[target].value):
                    continue
                incoming[target].add((owner, label))
    # Method dictionaries are shared. Delay cuts until every owner of the
    # class has a closed flow, then retain the union of their method uses.
    groups = defaultdict(set)
    for index, (class_id, _, methods) in candidates.items():
        if not methods:
            groups[class_id].add(index)
    private_groups = {key for key, members in groups.items()
                      if key not in roots and incoming[key] == {(member, "class") for member in members}}
    weak_targets = {target for node in graph.nodes if node.kind == "weakref"
                    for label, target in node.references if label == "weak_target"}

    def disposable(value):
        # Dropping a last strong reference must not release a captured cell,
        # a default argument with a finalizer, or an observed weak target.
        if type(value) in _SCALARS:
            return True
        return (type(value) is FunctionType and ids.get(id(value)) not in weak_targets
                and value.__closure__ is None and value.__defaults__ is None
                and value.__kwdefaults__ is None and not vars(value))

    proven = defaultdict(list)
    for index, (class_id, state_id, methods) in candidates.items():
        if not methods and (class_id not in private_groups or state_id in roots
                            or incoming[state_id] != {(index, "dict")}):
            continue
        cls = graph.nodes[class_id].value
        state = graph.nodes[state_id].value
        if type(state) is not dict or any(type(key) is not str for key in state):
            plan.reasons[index] = "unproven instance mapping"
            continue
        flow = AliasFlow(graph, ids, graph.nodes[index].value, state, mutable)
        try:
            unresolved = _seed(flow, index, state_id, methods, incoming, roots)
        except Escape as exc:
            plan.reasons[index] = str(exc)
            continue
        if not methods and (unresolved or not flow.queued):
            continue
        implementation = lookup(cls, "__call__")
        if type(implementation) is FunctionType:
            flow.enqueue(implementation, (0,), method=True)
        reports = plan.flows if methods else plan.captured
        summary = reports[index] = flow.run()
        summary["unresolved_aliases"] = unresolved
        summary["captured_paths"] = flow.carriers
        summary["class_aliases"] = len(incoming[class_id] - {(index, "class")})
        summary["self_fields"] = sorted(flow.self_fields)
        if (class_id in roots or state_id in roots or unresolved
                or (summary["class_aliases"] and class_id not in private_groups)
                or incoming[state_id] != {(index, "dict")} or not flow.self_fields.keys() <= flow.fields
                or any(root == index and label not in {"app", "dispatch_app"}
                       for label, root in graph.roots.items())):
            plan.reasons[index] = "external alias"
            continue
        if flow.escapes or (implementation is not None and type(implementation) is not FunctionType):
            plan.reasons[index] = "dynamic access or receiver escape"
            continue
        proven[class_id].append((index, state_id, flow))

    for class_id, proofs in proven.items():
        if class_id in private_groups and len(proofs) != len(groups[class_id]):
            continue
        cls = graph.nodes[class_id].value
        used = set().union(*(flow.methods for _, _, flow in proofs))
        # Only prune ancestors exclusively owned by this receiver's hierarchy.
        # Other subclasses and aliases keep their entire method dictionaries.
        private = {cls}
        for base in cls.__mro__[1:-1]:
            owners = {c for c in private if base in c.__bases__}
            if any(id(c.__bases__) not in ids for c in owners):
                continue
            allowed = {(ids[id(c.__bases__)], str(c.__bases__.index(base))) for c in owners}
            if (not owners or ids[id(base)] in roots or incoming[ids[id(base)]] != allowed
                    or any(incoming[ids[id(c.__bases__)]] != {(ids[id(c)], "bases")}
                           or ids[id(c.__bases__)] in roots for c in owners)):
                continue
            private.add(base)
        for base in private:
            dead = {name for name, value in vars(base).items()
                    if type(value) is FunctionType and value not in used
                    and (not name.startswith("__") or name == "__init__") and name not in {"bases", "metaclass"}}
            plan.omitted[id(base)] = plan.cuts[ids[id(base)]] = dead
            plan.methods += len(dead)
        for index, state_id, flow in proofs:
            unused = {name for name, value in flow.state.items()
                      if name not in flow.fields and disposable(value)}
            plan.omitted[id(flow.receiver)] = unused
            plan.cuts[state_id] = {
                "value:" + key[4:] for key, target in graph.nodes[state_id].references
                if key.startswith("key:") and graph.nodes[target].value in unused
            }
            plan.fields += len(unused)
        plan.calls += len(used)
    return plan
