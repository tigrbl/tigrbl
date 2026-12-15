"""Plan object relocations and identify unresolved dependencies before emission."""

import builtins
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from enum import Enum
from importlib import import_module
import struct
import sys
from types import BuiltinFunctionType, MappingProxyType, ModuleType
from typing import Mapping

from .graph import ExecutableGraph
from .ir import ReferenceKind


class Disposition(str, Enum):
    EMBEDDED = "embedded"
    STARTUP = "startup_binding"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class Relocation:
    node: int
    kind: str
    disposition: Disposition
    recipe: str
    references: tuple[tuple[str, int], ...]
    payload: tuple = ()


@dataclass(frozen=True, slots=True)
class Blocker:
    node: int
    reason: str
    detail: str
    offset: int | None = None
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class Namespace:
    module: str
    bindings: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class LinkedInnerCall:
    protocol: str
    path: str
    method: str
    operation: int
    session: int
    adapter: int
    phases: int


@dataclass(frozen=True, slots=True)
class LinkedProgram:
    roots: Mapping[str, int]
    records: tuple[Relocation, ...]
    blockers: tuple[Blocker, ...]
    namespaces: tuple[Namespace, ...]
    inner_calls: tuple[LinkedInnerCall, ...] = ()

    def require_resolved(self) -> None:
        if self.blockers:
            first = self.blockers[0]
            raise ValueError(
                f"Object linking blocked by {len(self.blockers)} unresolved references: "
                f"node {first.node}: {first.reason}: {first.detail}"
            )


def _type_name(cls: type) -> str:
    module = type.__getattribute__(cls, "__module__")
    name = type.__getattribute__(cls, "__qualname__")
    return f"{module}.{name}" if type(module) is str else name


def _literal(value):
    cls = type(value)
    if cls is bytes:
        return ("bytes", value.hex())
    if cls is int:
        return ("int", hex(value))
    if cls is float:
        return ("float64", struct.pack(">d", value).hex())
    if cls is complex:
        return ("complex128", struct.pack(">dd", value.real, value.imag).hex())
    if value is Ellipsis:
        return ("ellipsis",)
    if value is NotImplemented:
        return ("not_implemented",)
    return (cls.__name__, value)


def _startup_symbol(value):
    if type(value) is BuiltinFunctionType:
        owner = value.__self__
        if type(owner) is ModuleType:
            module = vars(owner).get("__name__")
            if type(module) is str and sys.modules.get(module) is owner and vars(owner).get(value.__name__) is value:
                return module, value.__name__
    elif issubclass(type(value), type):
        module = type.__getattribute__(value, "__module__")
        name = type.__getattribute__(value, "__name__")
        if module == "builtins" and vars(builtins).get(name) is value:
            return module, name
    return None


def _classify(index, node, target_modules):
    kind = node.kind
    value = node.value
    embedded, startup, blocked = Disposition
    if kind == "constant":
        return embedded, "literal", _literal(value), None
    if kind == "code":
        # Keep the Python code image relocatable. Constants are graph edges,
        # rather than a second set of objects embedded in a marshal stream.
        layout = (
            node.code.python_version, value.co_code.hex(), getattr(value, "co_exceptiontable", b"").hex(),
            value.co_linetable.hex(), value.co_filename, value.co_firstlineno,
            value.co_name, getattr(value, "co_qualname", value.co_name), value.co_flags, value.co_stacksize,
            value.co_argcount, value.co_posonlyargcount, value.co_kwonlyargcount, value.co_nlocals,
            value.co_names, value.co_varnames, value.co_cellvars, value.co_freevars,
        )
        return embedded, "code_image", layout, None
    if kind in {"tuple", "list"}:
        return embedded, kind, (), None
    if kind == "deque":
        return startup, "restore_deque", (value.maxlen,), None
    if kind == "cell":
        return startup, "allocate_and_fill_cell", (), None
    if kind == "weakref":
        if value() is None:
            return startup, "allocate_dead_weakref", (), None
        return startup, "bind_weakref", (), None
    if type(value) is object:
        return startup, "allocate_identity_token", (), None
    if kind == "function":
        return startup, "restore_function_and_namespace", (value.__qualname__,), None
    if kind in {"method", "partial", "descriptor"}:
        return startup, f"bind_{kind}", (_type_name(type(value)),), None
    if kind == "mapping" and type(value) is dict:
        return startup, "restore_ordered_dict", (), None
    if kind in {"set", "frozenset"}:
        return startup, f"restore_{kind}", (), None
    if kind == "module":
        name = vars(value).get("__name__", "")
        if type(name) is not str:
            name = ""
        if sys.modules.get(name) is not value:
            return blocked, "module_identity_unbound", (), Blocker(index, "module_identity_unbound", name)
        if name in target_modules:
            return startup, "import_module", (name,), None
        return blocked, "module_not_declared", (), Blocker(index, "module_not_declared", name)
    if kind == "native":
        symbol = _startup_symbol(value)
        if symbol is not None:
            module, name = symbol
            if module in target_modules:
                return startup, "resolve_native_symbol", symbol, None
            detail = f"{module}.{name}"
        else:
            detail = _type_name(type(value))
        return blocked, "native_symbol_unbound", (), Blocker(index, "native_symbol_unbound", detail)
    reason = {
        "class": "class_construction_unbound",
        "instance": "instance_reconstruction_unbound",
        "opaque": "opaque_object",
        "mapping": "mapping_view_backing_unbound",
    }.get(kind, "representation_unsupported")
    cls = value if issubclass(type(value), type) else type(value)
    return blocked, reason, (), Blocker(index, reason, _type_name(cls))


def _import_blockers(index, node, target_modules):
    for block in node.code.blocks:
        for position, instruction in enumerate(block.instructions):
            if instruction.opcode != "IMPORT_NAME":
                continue
            name = next(
                (ref.value for ref in instruction.references if ref.kind is ReferenceKind.NAME),
                "",
            )
            prefix = block.instructions[position - 2:position] if position >= 2 else ()
            if len(prefix) == 2 and all(row.opcode == "LOAD_CONST" for row in prefix):
                level = prefix[0].references[0].value
                if type(level) is int and level == 0 and name in target_modules:
                    continue
            code = node.code.source
            yield Blocker(
                index, "import_target_unresolved", str(name) or "<relative import>",
                instruction.offset, getattr(code, "co_qualname", code.co_name),
            )


def link_executable_graph(
    graph: ExecutableGraph, *, target_modules: tuple[str, ...] = ()
) -> LinkedProgram:
    """Build a relocatable object plan. Startup recipes are obligations, not calls."""
    modules = frozenset(("builtins", *target_modules))
    records, blockers = [], []
    namespace_ids = {}
    namespaces = []
    for index, node in enumerate(graph.nodes):
        disposition, recipe, payload, blocker = _classify(index, node, modules)
        if node.kind == "function":
            identity = id(node.value.__globals__)
            if identity not in namespace_ids:
                namespace_ids[identity] = len(namespaces)
                module = node.value.__globals__.get("__name__", "")
                namespaces.append((module if type(module) is str else "", {}))
            namespace_id = namespace_ids[identity]
            bindings = namespaces[namespace_id][1]
            payload = (*payload, namespace_id)
            if node.value.__builtins__ is not vars(builtins):
                blockers.append(Blocker(index, "custom_builtin_namespace", node.value.__qualname__))
            for name, target in node.references:
                if name.startswith("global:"):
                    bindings[name.removeprefix("global:")] = target
                value = graph.nodes[target].value
                if (
                    name.startswith(("global:", "builtin:", "attribute:", "observed:"))
                    and any(value is dynamic for dynamic in (
                        builtins.eval, builtins.exec, builtins.globals,
                        builtins.__import__, builtins.compile, import_module,
                    ))
                ):
                    blockers.append(Blocker(
                        index, "dynamic_namespace_unresolved", f"{node.value.__qualname__}: {name}"
                    ))
        records.append(Relocation(index, node.kind, disposition, recipe, node.references, payload))
        if blocker is not None:
            blockers.append(blocker)
        if node.code is not None:
            blockers.extend(_import_blockers(index, node, modules))
    inner_calls = tuple(
        LinkedInnerCall(
            call.protocol, call.path, call.method, call.operation,
            graph.roots[call.session], graph.roots[call.adapter], graph.roots[call.phases],
        )
        for call in graph.inner_calls
    )
    for protocol, path, detail in graph.dispatch_issues:
        root = graph.roots[f"inner:{protocol}:{path}:session"]
        blockers.append(Blocker(root, "inner_dispatch_unresolved", detail))
    return LinkedProgram(
        MappingProxyType(dict(graph.roots)), tuple(records), tuple(blockers),
        tuple(Namespace(module, tuple(bindings.items())) for module, bindings in namespaces),
        inner_calls,
    )


def linker_report(program: LinkedProgram, *, include_blockers: bool = False) -> dict:
    """Summarize recipes and include root-to-reference paths without dumping values."""
    counts = defaultdict(Counter)
    for record in program.records:
        counts[record.disposition.value][record.recipe] += 1
    reasons = Counter(item.reason for item in program.blockers)
    report = {
        "objects": len(program.records),
        "shared_function_namespaces": len(program.namespaces),
        "dispositions": {key: dict(value) for key, value in counts.items()},
        "blocker_counts": dict(reasons),
        "blocked_objects": len({item.node for item in program.blockers}),
        "object_link_resolved": not program.blockers,
        "inner_calls": [
            {
                "protocol": call.protocol, "path": call.path, "method": call.method,
                "operation": call.operation, "session_node": call.session,
                "adapter_node": call.adapter, "phases_node": call.phases,
            }
            for call in program.inner_calls
        ],
    }

    parents = {}
    queue = deque()
    for label, index in program.roots.items():
        if index not in parents:
            parents[index] = (None, label)
            queue.append(index)
    while queue:
        parent = queue.popleft()
        record = program.records[parent]
        labels = {}
        if record.kind == "mapping":
            for label, index in record.references:
                key = program.records[index]
                if label.startswith("key:") and key.payload[:1] == ("str",) and key.payload[1].isidentifier():
                    labels[f"value:{label[4:]}"] = f"field:{key.payload[1]}"
        for label, index in record.references:
            if index not in parents:
                parents[index] = (parent, labels.get(label, label))
                queue.append(index)

    examples = {}
    details = []
    for item in program.blockers:
        if not include_blockers and item.reason in examples:
            continue
        path = []
        current = item.node
        while current in parents:
            current, label = parents[current]
            path.append(label)
        row = {"node": item.node, "reason": item.reason, "detail": item.detail, "path": path[::-1]}
        if item.offset is not None:
            row["offset"] = item.offset
        if item.origin is not None:
            row["origin"] = item.origin
        examples.setdefault(item.reason, row)
        if include_blockers:
            details.append(row)
    report["examples"] = examples
    if include_blockers:
        report["blockers"] = details
    return report
