"""Capture code and references from an already-built app without running its handlers."""

import abc
import builtins
from collections import deque
from dataclasses import dataclass
import dis
import sys
from functools import partial
from inspect import getattr_static
from types import (
    BuiltinFunctionType,
    CellType,
    CodeType,
    FunctionType,
    GetSetDescriptorType,
    MappingProxyType,
    MemberDescriptorType,
    MethodDescriptorType,
    MethodType,
    MethodWrapperType,
    ModuleType,
    WrapperDescriptorType,
    UnionType,
)
from typing import Any, Mapping
from weakref import ReferenceType

from ..models import KernelPlan
from ..utils import _canonicalize_app
from .dispatch import InnerCall, inner_dispatch_roots
from .analysis import analyze
from .specialize import generated_reads, specialize
from .ir import CodeGraph
from .lower import lower_code
from contextvars import Context, ContextVar

from .native_deps import native_constructor_args
from .namespaces import absolute_name, captured_module, imported_alias, imported_symbols, module_projection


@dataclass(frozen=True, slots=True)
class ObjectNode:
    kind: str
    value: Any
    references: tuple[tuple[str, int], ...]
    code: CodeGraph | None = None


@dataclass(frozen=True, slots=True)
class ExecutableGraph:
    """In-process compiler input. Node IDs preserve aliases and cycles."""

    plan: KernelPlan
    roots: Mapping[str, int]
    nodes: tuple[ObjectNode, ...]
    inner_calls: tuple[InnerCall, ...] = ()
    dispatch_issues: tuple[tuple[str, str, str], ...] = ()
    # (weak target index, actual module dictionary, field, carrier index)
    weak_bindings: tuple[tuple[int, dict, str, int], ...] = ()

    @property
    def callable_nodes(self) -> tuple[int, ...]:
        return tuple(index for index, node in enumerate(self.nodes) if callable(node.value))


def _class_namespace(cls):
    return type.__getattribute__(cls, "__dict__")


def _instance_state(value, cls):
    state = []
    has_layout = False
    found_dict = False
    for base in type.__getattribute__(cls, "__mro__"):
        namespace = _class_namespace(base)
        for name, descriptor in namespace.items():
            if type(descriptor) is MemberDescriptorType:
                has_layout = True
                try:
                    item = descriptor.__get__(value, cls)
                except AttributeError:
                    continue
                state.append((f"slot:{len(state)}:{name}", item))
        descriptor = namespace.get("__dict__")
        if not found_dict and type(descriptor) is GetSetDescriptorType:
            has_layout = found_dict = True
            state.append(("dict", descriptor.__get__(value, cls)))
    return has_layout, state


def _function_links(fn):
    names = {}
    module_attributes = {}
    code = fn.__code__
    closure = dict(zip(code.co_freevars, fn.__closure__ or ()))
    pending = [code]
    for body in pending:
        origin = None
        import_owner = None
        locals_ = {}
        previous = []
        projected = None
        if {"__import__", "globals", "eval", "exec"}.intersection(body.co_names):
            projected = lower_code(body)
            literals = analyze(projected, {}).literals
            for block in projected.blocks:
                for index, instruction in enumerate(block.instructions):
                    if instruction.opcode != "LOAD_GLOBAL":
                        continue
                    folded = specialize(projected, instruction, block.instructions[index + 1:index + 16],
                                        fn.__globals__, fn.__builtins__, (), literals)
                    if not folded:
                        continue
                    operation, _ = folded
                    data = operation.references[-1].value
                    if operation.opcode == "SELECT_NAMESPACE":
                        for _, (module, fields) in data[1]:
                            prefix = module.__name__
                            names[f"import:{prefix}"] = module
                            for field, target in fields:
                                module_attributes[f"attribute:{prefix}.{field}"] = target
                    elif operation.opcode in ("GLOBAL_ITEM", "GLOBAL_MAPPING") and data in fn.__globals__:
                        names[f"global:{data}"] = fn.__globals__[data]
                    elif operation.opcode == "STATIC_BODY":
                        pending.append(data)
                    elif operation.opcode == "SELECT_BODY":
                        pending.extend(code for _, code in data[1])
        for item in dis.get_instructions(body):
            if item.opname == "EXTENDED_ARG":
                continue
            if item.opname in {"LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS"}:
                name = item.argval
                origin = None
                if name in fn.__globals__:
                    value = fn.__globals__[name]
                    names[f"global:{name}"] = value
                    origin = (name, value)
                elif name in fn.__builtins__:
                    origin = (name, fn.__builtins__[name])
                    names[f"builtin:{name}"] = origin[1]
            elif item.opname in {"LOAD_FAST", "LOAD_FAST_CHECK"}:
                origin = locals_.get(item.argval)
            elif item.opname == "LOAD_DEREF":
                origin = None
                if body is code and item.argval in closure:
                    try:
                        origin = (item.argval, closure[item.argval].cell_contents)
                    except ValueError:
                        pass
            elif item.opname == "STORE_FAST":
                locals_[item.argval] = origin
                origin = None
            elif item.opname == "IMPORT_NAME":
                origin = None
                import_owner = None
                if len(previous) == 2 and all(op.opname == "LOAD_CONST" for op in previous):
                    level, fields = (op.argval for op in previous)
                    absolute = absolute_name(fn.__globals__, item.argval, level)
                    module = captured_module(absolute)
                    if module is not None:
                        origin = (absolute, module)
                        import_owner = origin
                        names[f"import:{absolute}"] = module
                        if fields is None and "." in absolute:
                            parent = absolute.partition(".")[0]
                            root = captured_module(parent)
                            if root is not None:
                                names[f"import:{parent}"] = root
                                origin = import_owner = (parent, root)
                        symbols = imported_symbols(fn.__globals__, item.argval, level, fields)
                        if (absolute.partition(".")[0] not in sys.stdlib_module_names
                                and (fields is None or symbols and any(type(v) is ModuleType for _, v in symbols[1]))):
                            if projected is None:
                                projected = lower_code(body)
                            tail = next((block.instructions[index + 1:index + 4] for block in projected.blocks
                                         for index, op in enumerate(block.instructions[:-1])
                                         if op.offset == item.offset), ())
                            child = imported_alias(absolute, fields, tail, {})
                            if child is not None:
                                names[f"import:{child.__name__}"] = child
                                reads = generated_reads(projected, fn.__globals__, fn.__builtins__, (), analyze(projected, {}).literals)
                                projection = module_projection(projected, child, tail[1], reads)
                                if projection is not None:
                                    for field, target in projection[1]:
                                        module_attributes[f"attribute:{child.__name__}.{field}"] = target
                            elif fields is None and "." not in absolute and tail:
                                reads = generated_reads(projected, fn.__globals__, fn.__builtins__, (), analyze(projected, {}).literals)
                                symbols = module_projection(projected, module, tail[0], reads)
                        if symbols is not None:
                            for field, target in symbols[1]:
                                module_attributes[f"attribute:{absolute}.{field}"] = target
            elif (item.opname in {"LOAD_ATTR", "LOAD_METHOD"} and origin is not None
                  or item.opname == "IMPORT_FROM" and import_owner is not None):
                prefix, owner = import_owner if item.opname == "IMPORT_FROM" else origin
                attribute = item.argval
                label = f"{prefix}.{attribute}"
                try:
                    value = getattr_static(owner, attribute)
                except AttributeError:
                    origin = None
                else:
                    # LOAD_ATTR reads the restored instance at runtime. Its
                    # observed value is a discovery hint, not a captured alias.
                    kind = "attribute" if type(owner) is ModuleType else "observed"
                    key = f"{kind}:{label}"
                    if key in module_attributes and module_attributes[key] is not value:
                        key = f"{key}:{len(module_attributes)}"
                    module_attributes[key] = value
                    origin = (label, value)
            else:
                origin = None
                import_owner = None
                if item.opcode in dis.hasjrel or item.opcode in dis.hasjabs or item.opcode in getattr(dis, "hasjump", ()):
                    locals_.clear()
            previous = [*previous[-1:], item]
        pending.extend(item for item in body.co_consts if type(item) is CodeType)
    return (*names.items(), *module_attributes.items())


def _edges(value):
    cls = type(value)
    if cls in (str, bytes, int, float, complex, bool, type(None), type(Ellipsis), type(NotImplemented)):
        return "constant", ()
    if cls is UnionType:
        return "union", (("arguments", value.__args__),)
    if cls is slice:
        return "slice", (("start", value.start), ("stop", value.stop), ("step", value.step))
    if cls is FunctionType:
        links = [
            ("code", value.__code__), ("defaults", value.__defaults__),
            ("kwdefaults", value.__kwdefaults__), ("closure", value.__closure__),
            ("dict", value.__dict__),
            *_function_links(value),
        ]
        return "function", links
    if cls is CodeType:
        return "code", (("constants", value.co_consts),)
    if cls is CellType:
        try:
            return "cell", (("contents", value.cell_contents),)
        except ValueError:
            return "cell", ()
    if cls is ContextVar:
        try:
            default = Context().run(value.get)
        except LookupError:
            return "contextvar", ()
        return "contextvar", (("default", default),)
    if cls is ReferenceType:
        return "weakref", (("weak_target", value()), ("callback", value.__callback__))
    if cls is deque:
        return "deque", tuple((str(i), item) for i, item in enumerate(value))
    if cls is MethodType:
        return "method", (("function", value.__func__), ("receiver", value.__self__))
    if cls in (BuiltinFunctionType, MethodWrapperType):
        return "native", (("receiver", value.__self__),)
    if cls in (MethodDescriptorType, WrapperDescriptorType):
        return "native", (("owner", value.__objclass__),)
    if cls is partial:
        return "partial", (("function", value.func), ("args", value.args), ("keywords", value.keywords))
    if cls in (staticmethod, classmethod):
        return "descriptor", (("function", value.__func__),)
    if cls is property:
        return "descriptor", (("get", value.fget), ("set", value.fset), ("delete", value.fdel))
    if cls is ModuleType:
        # The linker must resolve module references. Walking all module globals
        # here would mistake an import reference for a fully linked namespace.
        return "module", ()
    if issubclass(cls, type):
        if (type.__getattribute__(value, "__module__") == "builtins"
                and vars(builtins).get(type.__getattribute__(value, "__name__")) is value):
            return "native", ()
        namespace = _class_namespace(value)
        virtual = ()
        if issubclass(cls, abc.ABCMeta) and "_abc_impl" in namespace:
            virtual = tuple(
                (f"virtual:{index}", reference)
                for index, reference in enumerate(abc._get_dump(value)[0])
            )
        return "class", (
            ("metaclass", cls),
            ("bases", type.__getattribute__(value, "__bases__")),
            *namespace.items(),
            *virtual,
        )
    if cls in (dict, MappingProxyType):
        return "mapping", tuple(
            pair
            for index, (key, item) in enumerate(value.items())
            for pair in ((f"key:{index}", key), (f"value:{index}", item))
        )
    if cls in (tuple, list, set, frozenset):
        return cls.__name__, tuple((str(index), item) for index, item in enumerate(value))
    has_layout, state = _instance_state(value, cls)
    if issubclass(cls, dict):
        has_layout = True
        for index, (key, item) in enumerate(dict.items(value)):
            state.extend(((f"key:{index}", key), (f"value:{index}", item)))
    elif issubclass(cls, list):
        has_layout = True
        state.extend((f"item:{index}", item) for index, item in enumerate(list.__iter__(value)))
    elif issubclass(cls, tuple):
        has_layout = True
        state.extend((f"item:{index}", item) for index, item in enumerate(tuple.__iter__(value)))
    elif issubclass(cls, set):
        has_layout = True
        state.extend((f"item:{index}", item) for index, item in enumerate(set.__iter__(value)))
    elif issubclass(cls, frozenset):
        has_layout = True
        state.extend((f"item:{index}", item) for index, item in enumerate(frozenset.__iter__(value)))
    return ("instance" if has_layout else "opaque"), (("class", cls), *state)


def _capture(roots: Mapping[str, Any], max_nodes: int | None, *, include_native_state=False, existing=()):
    from .native_deps import NativeDependencies
    owners = NativeDependencies() if include_native_state else None
    ids = {id(node.value): i for i, node in enumerate(existing)}
    pending: list[Any] = []

    def register(value: Any) -> int:
        identity = id(value)
        if identity not in ids:
            if max_nodes is not None and len(ids) >= max_nodes:
                raise ValueError(f"Executable graph exceeds {max_nodes} object nodes")
            ids[identity] = len(ids)
            pending.append(value)
        return ids[identity]

    root_ids = {name: register(value) for name, value in roots.items()}
    nodes = list(existing)
    for value in pending:
        kind, edges = _edges(value)
        if include_native_state and kind in ("instance", "opaque"):
            args = native_constructor_args(value, owners)
            if args is not None:
                edges = (*edges, ("native_constructor_args", args))
        code = lower_code(value) if kind == "code" else None
        nodes.append(ObjectNode(kind, value, tuple((name, register(item)) for name, item in edges), code))
    return MappingProxyType(root_ids), tuple(nodes)


def capture_app(kernel: Any, app: Any, *, max_nodes: int | None, include_native_state=False) -> ExecutableGraph:
    if kernel is None:
        plan, inner_roots, inner_calls, issues = KernelPlan(), {}, (), ()
    else:
        plan = kernel._semantic_executable_plan(app)
        inner_roots, inner_calls, issues = inner_dispatch_roots(kernel, app, plan)
    entry = app
    if type(app) is not FunctionType:
        implementation = getattr_static(type(app), "__call__", None)
        if type(implementation) is FunctionType:
            entry = MethodType(implementation, app)
    roots, nodes = _capture(
        {"entry": entry, "app": app, "dispatch_app": _canonicalize_app(app), "plan": plan, **inner_roots},
        max_nodes, include_native_state=include_native_state,
    )
    graph = ExecutableGraph(plan, roots, nodes, inner_calls, issues)
    if include_native_state:
        from .weak_owners import link_namespace_owners
        graph = link_namespace_owners(graph, max_nodes)
    return graph
