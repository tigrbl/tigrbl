"""Identity-preserving native startup recipes for supported object layouts."""

import abc
import builtins
from collections import defaultdict, deque
import collections.abc as collection_protocols
from contextvars import Context, ContextVar
from functools import _lru_cache_wrapper, lru_cache, partial
import gc
import random
import struct
from inspect import getattr_static
import re
import sys
from _thread import LockType, RLock, _local
from types import (
    BuiltinFunctionType, CellType, ClassMethodDescriptorType, FunctionType, GenericAlias,
    GetSetDescriptorType, MappingProxyType, MemberDescriptorType, MethodDescriptorType,
    MethodType, ModuleType, SimpleNamespace, WrapperDescriptorType,
)
from typing import Any, Generic, ParamSpec, TypeVar
import typing
import types
from weakref import ReferenceType

from .native_deps import CAPSULE_TYPE, NativeDependencyError, extension_module, host_native_type, is_extension_type
from .startup_order import pool_reference as _ref


class StartupBindingError(ValueError):
    pass


_FRAME_BUILTINS = {"__import__", "breakpoint", "compile", "eval", "exec", "globals", "locals", "super", "vars"}


_CACHE_PARAMETERS = (
    lru_cache()(lambda: None).cache_parameters.__code__,
    lru_cache(lambda: None).cache_parameters.__code__,
)


def cache_config(value):
    # Inspect the standard decorator's closure without invoking a possibly
    # replaced cache_parameters callback or re-running any cached function.
    parameters = vars(value).get("cache_parameters")
    info = _lru_cache_wrapper.cache_info(value)
    if type(parameters) is not FunctionType or not any(parameters.__code__ is c for c in _CACHE_PARAMETERS):
        raise StartupBindingError("unknown cache parameter provider")
    cells = dict(zip(parameters.__code__.co_freevars, parameters.__closure__))
    typed = cells["typed"].cell_contents
    wrapped = vars(value).get("__wrapped__")
    if (type(typed) is not bool or type(wrapped) is not FunctionType
            or not any(obj is wrapped for obj in gc.get_referents(value))):
        raise StartupBindingError("unsupported cache callable or key policy")
    return info.maxsize, typed


_VIEW_TYPES = {
    id(type({}.keys())): "PyDictKeys_Type",
    id(type({}.values())): "PyDictValues_Type",
    id(type({}.items())): "PyDictItems_Type",
}


_HOST_TYPES = {
    id(value): name for name, value in vars(types).items()
    if type(value) is type and value.__module__ in ("builtins", "types")
}
if CAPSULE_TYPE is not None:
    _HOST_TYPES[id(CAPSULE_TYPE)] = "CapsuleType"


def requires_frame(name, value):
    return name in _FRAME_BUILTINS and vars(builtins).get(name) is value


def is_host_builtin(value):
    return (
        isinstance(value, (type, BuiltinFunctionType))
        and vars(builtins).get(value.__name__) is value
        and value.__name__ not in _FRAME_BUILTINS
    )


def _instance_dict(value):
    for owner in type(value).__mro__:
        descriptor = vars(owner).get("__dict__")
        if type(descriptor) is GetSetDescriptorType:
            return descriptor.__get__(value, type(value))
    return {}


class StartupBindings:
    def __init__(self, reserve, function_slot, string, strongly_bound, dependencies, constructor_args,
                 reachability=None, *, namespace_linker):
        self.namespace_linker = namespace_linker
        self.cache_restores = []
        self.activations = []
        self.resource_slots = {}
        self.resource_owners = {}
        self.resource_weakrefs = 0
        self.snapshot_sizes = {}
        self.snapshot_cache = {}
        self.reachability = reachability
        self.reserve = reserve
        self.function_slot = function_slot
        self.string = string
        self.strongly_bound = strongly_bound
        self.dependencies = dependencies
        self.constructor_args = constructor_args
        self.constructors = []
        self.pending = []
        self.virtual_registrations = []

    def defer(self, value, expression):
        slot = self.reserve(value, expression)
        self.pending.append((value, slot))
        return slot

    def function(self, value):
        return self.reserve(value, f'PyObject_GetAttrString(module, "body_{self.function_slot(value)}")')

    def native_type_binding(self, cls):
        if id(cls) in _VIEW_TYPES:
            return f"Py_NewRef((PyObject *)&{_VIEW_TYPES[id(cls)]})"
        if self.dependencies is None or type.__getattribute__(cls, "__module__") == "builtins":
            return None
        try:
            witness = self.dependencies.type_witness(cls)
            if not witness and (registration := self.dependencies.registered_type(cls)):
                args = ", ".join(self.string(part.encode()) for part in registration)
                return f"registered_native_type({args})"
        except NativeDependencyError as exc:
            raise StartupBindingError(str(exc)) from exc
        if witness:
            module, name = (self.string(part.encode()) for part in witness)
            return f"linked_symbol_type({module}, {name})"
        return None

    def extension_symbol(self, value):
        if self.dependencies is None:
            return None
        if isinstance(value, type):
            name = type.__getattribute__(value, "__module__")
        else:
            name = getattr_static(value, "__module__", None)
            if type(name) in (GetSetDescriptorType, MemberDescriptorType):
                name = name.__get__(value, type(value))
        if type(name) is not str:
            return None
        try:
            return self.dependencies.resolve(value, name)
        except NativeDependencyError as exc:
            raise StartupBindingError(str(exc)) from exc

    def capture_virtual_subclasses(self, cls, slot, *, host_abc=False):
        for reference in abc._get_dump(cls)[0]:
            child = reference()
            if child is not None and (
                not host_abc or child.__module__.partition(".")[0] not in sys.stdlib_module_names
            ):
                self.virtual_registrations.append((slot, child))
        return slot

    def class_slot(self, cls, slot_for):
        metaclass = type(cls)
        namespace = type.__getattribute__(cls, "__dict__")
        # Fill class attributes after allocating the type so methods may close
        # over the original class identity without recursive initialization.
        # Type creation hooks of the captured classes have already run.
        name = _ref(slot_for(type.__getattribute__(cls, "__name__")))
        bases = _ref(slot_for(type.__getattribute__(cls, "__bases__")))
        slots = _ref(slot_for(namespace["__slots__"])) if "__slots__" in namespace else "NULL"
        if metaclass is cls:
            # Allocate with the compatible base first, then close the cycle
            # using the normal checked __class__ assignment.
            base = cls.__bases__[0] if len(cls.__bases__) == 1 else None
            if base is None or not issubclass(base, type) or cls.__basicsize__ != base.__basicsize__:
                raise StartupBindingError("unsupported self-typed class layout")
            metaclass = base
        meta = _ref(slot_for(metaclass))
        abc_init = int(issubclass(metaclass, abc.ABCMeta) and "_abc_impl" in namespace)
        slot = self.defer(cls, f"make_native_type({meta}, {name}, {bases}, {slots}, {abc_init})")
        return self.capture_virtual_subclasses(cls, slot) if abc_init else slot

    def bind(self, value, slot_for):
        cls = type(value)
        if id(value) in _HOST_TYPES:
            name = self.string(_HOST_TYPES[id(value)].encode())
            return self.reserve(value, f'resolve_host_symbol("types", {name})')
        if cls is slice:
            fields = ", ".join(_ref(slot_for(x)) for x in (value.start, value.stop, value.step))
            return self.reserve(value, f"PySlice_New({fields})")
        if cls is types.UnionType:
            fields = ", ".join(_ref(slot_for(x)) for x in value.__args__)
            return self.reserve(value, f"build_union(PyTuple_Pack({len(value.__args__)}, {fields}))")
        if cls is ModuleType:
            if self.dependencies and (extension := extension_module(value)):
                try:
                    self.dependencies.link_module(extension)
                except NativeDependencyError as exc:
                    raise StartupBindingError(str(exc)) from exc
                return self.reserve(value, f"resolve_linked_symbol({self.string(extension.encode())}, NULL)")
            name = vars(value).get("__name__")
            if type(name) is str and sys.modules.get(name) is value and name.partition(".")[0] in sys.stdlib_module_names:
                return self.reserve(value, f"PyImport_ImportModule({self.string(name.encode())})")
            return self.namespace_linker.bind(value)
        if cls is CAPSULE_TYPE and self.dependencies:
            try:
                symbol = self.dependencies.capsule_symbol(value)
            except NativeDependencyError as exc:
                raise StartupBindingError(str(exc)) from exc
            if symbol:
                module, name = (self.string(part.encode()) for part in symbol)
                return self.reserve(value, f"resolve_linked_symbol({module}, {name})")
            raise StartupBindingError("capsule has no identity-checked extension export")
        if cls is object:
            return self.reserve(value, "PyObject_CallNoArgs((PyObject *)&PyBaseObject_Type)")
        if cls is list:
            return self.defer(value, "PyList_New(0)")
        if cls is dict:
            return self.defer(value, "PyDict_New()")
        if cls is set:
            return self.defer(value, "PySet_New(NULL)")
        if cls is frozenset:
            args = "".join(f", {_ref(slot_for(item))}" for item in value)
            return self.reserve(value, f"build_frozen_set(PyTuple_Pack({len(value)}{args}))")
        if cls is MappingProxyType:
            backing, = gc.get_referents(value)
            ref = _ref(slot_for(backing))
            return self.reserve(value, f"PyDictProxy_New({ref})")
        if cls is re.Pattern:
            pattern, flags = (_ref(slot_for(item)) for item in (value.pattern, value.flags))
            return self.reserve(value, f'call_host_two_args("re", "compile", {pattern}, {flags})')
        if cls is CellType:
            return self.defer(value, "PyCell_New(NULL)")
        if cls is ContextVar:
            if "\0" in value.name:
                raise StartupBindingError("context variable name contains a null byte")
            try:
                default = Context().run(value.get)
            except LookupError:
                ref = "NULL"
            else:
                ref = _ref(slot_for(default))
            return self.reserve(value, f"PyContextVar_New({self.string(value.name.encode())}, {ref})")
        if cls is ReferenceType:
            target = value()
            if target is None:
                return self.reserve(value, "make_dead_native_weakref()")
            live = self.reachability
            index = live.index_of(target) if live else None
            if live and index in live.resource_paths:
                self.resource_weakrefs += 1
                if index not in self.resource_slots:
                    owner, path = live.resource_paths[index]
                    root = slot_for(live.graph.nodes[owner].value)
                    kind = 2 if type(target) is FunctionType else int(issubclass(type(target), type))
                    label = (target.__qualname__ if kind == 2 else
                             type.__getattribute__(target if kind else type(target), "__name__"))
                    steps = _ref(slot_for(path))
                    expr = f"restored_target({_ref(root)}, {steps}, {_ref(slot_for(label))}, {kind})"
                    slot = self.reserve(object(), expr)
                    self.resource_slots[index] = slot
                    self.resource_owners[slot] = root
                owner = _ref(self.resource_slots[index])
            elif not self.strongly_bound(target):
                raise StartupBindingError("weak reference has no live target owned by the program")
            else:
                owner = _ref(slot_for(target))
            callback = value.__callback__
            handler = _ref(slot_for(callback)) if callback is not None else "NULL"
            return self.reserve(value, f"PyWeakref_NewRef({owner}, {handler})")
        if cls is deque:
            limit = _ref(slot_for(value.maxlen))
            return self.defer(value, f"make_native_deque({limit})")
        if value is defaultdict or value is deque:
            return self.reserve(value, f'resolve_host_symbol("collections", "{value.__name__}")')
        if cls in (LockType, RLock):
            if (cls is RLock and value._is_owned()) or not value.acquire(False):
                raise StartupBindingError("a held thread lock cannot be rebound at startup")
            value.release()
            constructor = "RLock" if cls is RLock else "allocate_lock"
            return self.reserve(value, f'construct_host_type("_thread", "{constructor}")')
        if cls is FunctionType:
            return self.function(value)
        if cls is _lru_cache_wrapper:
            size, typed = cache_config(value)
            fn = _ref(slot_for(value.__wrapped__))
            slot = self.defer(value, f"make_native_cache({fn}, {_ref(slot_for(size))}, {int(typed)})")
            diagnostics = self.namespace_linker.emitter.diagnostics
            identity = ("lru", id(value))
            if identity not in self.snapshot_cache:
                info = _lru_cache_wrapper.cache_info(value)
                if info.currsize or info.hits or info.misses:
                    from .cache_state import snapshot
                    try:
                        state = snapshot(value, size, typed, getattr(diagnostics, "compiler", "cc"))
                    except RuntimeError as exc:
                        raise StartupBindingError(str(exc)) from exc
                else:
                    state = (0, 0, ())
                self.snapshot_cache[identity] = state
            hits, misses, rows = self.snapshot_cache[identity]
            if rows or hits or misses:
                if rows and id(rows) not in diagnostics.nodes:
                    diagnostics.import_roots[f"cache:{diagnostics.nodes.get(id(value), slot)}"] = rows
                else:
                    entries = slot_for(rows)
                    limit = -1 if size is None else size
                    self.cache_restores.append(
                        f"if (restore_cache(PyTuple_GET_ITEM(pool, {slot}), "
                        f"PyTuple_GET_ITEM(pool, {slot_for(value.__wrapped__)}), {limit}, {int(typed)}, "
                        f"{hits}, {misses}, PyTuple_GET_ITEM(pool, {entries})) < 0) goto failed;")
                    diagnostics.analysis["populated_caches"] += 1
                    diagnostics.analysis["cache_entries"] += len(rows)
                    diagnostics.cache_states.append({
                        "node": diagnostics.nodes.get(id(value)),
                        "function": value.__wrapped__.__qualname__,
                        "maxsize": size, "typed": typed, "entries": len(rows),
                        "hits": hits, "misses": misses,
                    })
            return slot
        if cls is random.Random:
            identity = ("random", id(value))
            if identity not in self.snapshot_cache:
                version, words, _ = random.Random.getstate(value)
                if version != 3 or len(words) != 625:
                    raise StartupBindingError("unsupported random state version")
                self.snapshot_cache[identity] = struct.pack("<625I", *words)
            payload = _ref(slot_for(self.snapshot_cache[identity]))
            self.namespace_linker.emitter.diagnostics.analysis["random_states"] += 1
            return self.defer(value, f"restore_random({payload})")
        if cls is partial:
            target = _ref(slot_for(value.func))
            return self.defer(value, f'make_native_partial({target})')
        if value is partial:
            return self.reserve(value, 'resolve_host_symbol("functools", "partial")')
        if cls is MethodType:
            fn, self_ = (_ref(slot_for(item)) for item in (value.__func__, value.__self__))
            return self.reserve(value, f"PyMethod_New({fn}, {self_})")
        if cls is SimpleNamespace:
            return self.defer(value, 'construct_host_type("types", "SimpleNamespace")')
        if value is SimpleNamespace:
            return self.reserve(value, 'resolve_host_symbol("types", "SimpleNamespace")')
        if value is ReferenceType:
            return self.reserve(value, 'resolve_host_symbol("weakref", "ReferenceType")')
        if value is GenericAlias:
            return self.reserve(value, 'resolve_host_symbol("types", "GenericAlias")')
        if value is Any or value is Generic:
            return self.reserve(value, f'resolve_host_symbol("typing", "{value.__name__}")')
        if value is getattr(typing, "NoDefault", None):
            return self.reserve(value, 'resolve_host_symbol("typing", "NoDefault")')
        if cls is TypeVar or cls is ParamSpec:
            args = (
                value.__name__, value.__constraints__ if cls is TypeVar else (), value.__bound__,
                value.__default__, value.__module__,
            )
            refs = ", ".join(_ref(slot_for(item)) for item in args)
            flags = ", ".join(str(int(flag)) for flag in (
                value.__covariant__, value.__contravariant__, value.__infer_variance__,
            ))
            return self.reserve(value, f'make_native_typevar("{cls.__name__}", {refs}, {flags})')
        if cls is GenericAlias and not getattr(value, "__unpacked__", False):
            origin, args = (_ref(slot_for(item)) for item in (value.__origin__, value.__args__))
            return self.reserve(value, f"Py_GenericAlias({origin}, {args})")
        if value is abc.ABCMeta or value is abc.ABC:
            return self.reserve(value, f'resolve_host_symbol("abc", "{value.__name__}")')
        if cls is abc.ABCMeta and vars(collection_protocols).get(value.__name__) is value:
            slot = self.reserve(value, f'resolve_host_symbol("collections.abc", "{value.__name__}")')
            return self.capture_virtual_subclasses(value, slot, host_abc=True)
        if is_host_builtin(value):
            return self.reserve(value, f"native_builtin({self.string(value.__name__.encode())})")
        # Native module functions have stable host identities. A bound
        # instance method with the same name must keep its captured receiver.
        if cls is BuiltinFunctionType and type(value.__self__) is ModuleType:
            module = value.__self__
            name = vars(module).get("__name__")
            if (type(name) is str and name != "builtins" and name.partition(".")[0] in sys.stdlib_module_names
                    and sys.modules.get(name) is module and vars(module).get(value.__name__) is value):
                owner = _ref(slot_for(module))
                return self.reserve(value, f"PyObject_GetAttrString({owner}, {self.string(value.__name__.encode())})")
        if cls in (BuiltinFunctionType, types.MethodWrapperType) and value.__self__ is not None:
            receiver = value.__self__
            if type(receiver) is type and type(vars(receiver).get(value.__name__)) is ClassMethodDescriptorType:
                owner = _ref(slot_for(receiver))
                return self.reserve(value, f"PyObject_GetAttrString({owner}, {self.string(value.__name__.encode())})")
            if type(receiver) is type and is_host_builtin(receiver) and vars(receiver).get(value.__name__) is value:
                owner = _ref(slot_for(receiver))
                return self.reserve(value, f"PyObject_GetAttrString({owner}, {self.string(value.__name__.encode())})")
            descriptor = getattr_static(type(receiver), value.__name__, None)
            if type(descriptor) in (MethodDescriptorType, WrapperDescriptorType):
                bound = descriptor.__get__(receiver, type(receiver))
                if type(bound) is cls and bound == value:
                    raw = _ref(slot_for(descriptor))
                    target = _ref(slot_for(receiver))
                    return self.reserve(value, f"bind_descriptor({raw}, {target})")
        if cls in (WrapperDescriptorType, MethodDescriptorType, ClassMethodDescriptorType,
                   GetSetDescriptorType, MemberDescriptorType):
            owner, name = value.__objclass__, value.__name__
            linked_owner = (
                is_host_builtin(owner) or id(owner) in _HOST_TYPES or owner in (defaultdict, deque)
                or host_native_type(owner) or self.extension_symbol(owner) or self.native_type_binding(owner)
            )
            if linked_owner and vars(owner).get(name) is value:
                return self.reserve(
                    value, f"read_native_descriptor({_ref(slot_for(owner))}, {self.string(name.encode())})",
                )
            raise StartupBindingError(f"unlinked native descriptor {owner.__module__}.{value.__qualname__}")
        if cls is classmethod or cls is staticmethod:
            ctor = "PyClassMethod_New" if cls is classmethod else "PyStaticMethod_New"
            return self.reserve(value, f"{ctor}({_ref(slot_for(value.__func__))})")
        if cls is property:
            args = ", ".join(_ref(slot_for(item)) for item in (value.fget, value.fset, value.fdel, value.__doc__))
            return self.reserve(value, f"PyObject_CallFunctionObjArgs((PyObject *)&PyProperty_Type, {args}, NULL)")
        if isinstance(value, type) and (host := host_native_type(value)):
            module, name = (self.string(part.encode()) for part in host)
            return self.reserve(value, f"resolve_host_symbol({module}, {name})")
        if (callable(value) or is_extension_type(cls)) and (symbol := self.extension_symbol(value)):
            module, name = (self.string(part.encode()) for part in symbol)
            return self.reserve(value, f"resolve_linked_symbol({module}, {name})")
        if isinstance(value, type) and (binding := self.native_type_binding(value)):
            return self.reserve(value, binding)
        if isinstance(value, type) and is_extension_type(value):
            raise StartupBindingError(f"unlinked extension type {value.__module__}.{value.__qualname__}")
        if isinstance(value, type):
            return self.class_slot(value, slot_for)
        if cls is BuiltinFunctionType:
            raise StartupBindingError(f"unlinked native callable {value.__module__}.{value.__qualname__}")
        if issubclass(cls, _local) and cls.__new__ is _local.__new__ and cls.__init__ is object.__init__:
            if vars(value):
                raise StartupBindingError("nonempty thread-local state needs an owning thread")
            return self.reserve(value, f"PyObject_CallNoArgs({_ref(slot_for(cls))})")
        if self.constructor_args(value) is not None or is_extension_type(cls):
            layout = ("__basicsize__", "__itemsize__", "__dictoffset__", "__weakrefoffset__")
            if cls.__bases__ == (dict,) and all(getattr(cls, field) == getattr(dict, field) for field in layout):
                owner = _ref(slot_for(cls))
                return self.defer(value, f"make_native_dict_extension({owner})")
            args = self.constructor_args(value)
            if args is not None:
                slot = self.reserve(value, None)
                self.constructors.append((slot, cls, args))
                return slot
            raise StartupBindingError(
                f"native extension type {cls.__module__}.{cls.__qualname__} needs an instance state binding"
            )
        if issubclass(cls, tuple) and (cls.__new__ is tuple.__new__ or (
                cls.__basicsize__ == tuple.__basicsize__ and cls.__itemsize__ == tuple.__itemsize__)):
            owner = _ref(slot_for(cls))
            args = "".join(f", {_ref(slot_for(v))}" for v in tuple.__iter__(value))
            return self.defer(value, f"make_tuple_subtype({owner}, PyTuple_Pack({tuple.__len__(value)}{args}))")
        for container, native in ((dict, "PyDict_Type"), (list, "PyList_Type")):
            if issubclass(cls, container) and cls.__new__ is container.__new__:
                owner = _ref(slot_for(cls))
                return self.defer(value, f"make_native_container((PyTypeObject *){owner}, &{native})")
        if cls.__module__ == "builtins" or not (
            any(
                "__slots__" in vars(base) or type(vars(base).get("__dict__")) is GetSetDescriptorType
                for base in cls.__mro__
            )
        ):
            raise StartupBindingError(f"unsupported startup value of type {cls.__qualname__}")
        if cls.__new__ is not object.__new__ and type(cls.__new__) is not FunctionType:
            raise StartupBindingError(f"{cls.__qualname__} requires a native constructor binding")
        # Python constructors have already run. Rehydrate the captured
        # instance with the linked class layout instead of calling them again.
        typ = _ref(slot_for(cls))
        return self.defer(value, f"PyType_GenericAlloc((PyTypeObject *){typ}, 0)")

    def fill(self, value, slot, slot_for):
        obj = _ref(slot)
        cls = type(value)
        if cls is list:
            return [f"if (PyList_Append({obj}, {_ref(slot_for(item))}) < 0) goto failed;" for item in value]
        if cls is dict:
            dead = self.reachability.liveness.omitted.get(id(value)) if self.reachability else None
            return [
                f"if (PyDict_SetItem({obj}, {_ref(slot_for(key))}, {_ref(slot_for(item))}) < 0) goto failed;"
                for key, item in value.items() if not dead or key not in dead
            ]
        if cls is set:
            return [f"if (PySet_Add({obj}, {_ref(slot_for(item))}) < 0) goto failed;" for item in value]
        if cls is deque:
            return [
                f'value = PyObject_CallMethod({obj}, "append", "(O)", {_ref(slot_for(item))}); '
                "if (!value) goto failed; Py_DECREF(value);"
                for item in value
            ]
        if cls is CellType:
            try:
                target = value.cell_contents
            except ValueError:
                return []
            return [f"if (PyCell_Set({obj}, {_ref(slot_for(target))}) < 0) goto failed;"]
        if cls is partial:
            fields = ", ".join(_ref(slot_for(item)) for item in (
                value.func, value.args, value.keywords, vars(value),
            ))
            return [f"if (fill_native_partial({obj}, {fields}) < 0) goto failed;"]

        rows = []
        if issubclass(cls, dict):
            rows.extend(
                f"if (PyDict_SetItem({obj}, {_ref(slot_for(key))}, {_ref(slot_for(item))}) < 0) goto failed;"
                for key, item in dict.items(value)
            )
        elif issubclass(cls, list):
            rows.extend(
                f"if (PyList_Append({obj}, {_ref(slot_for(item))}) < 0) goto failed;"
                for item in list.__iter__(value)
            )
        class_object = isinstance(value, type)
        if class_object and cls is value:
            rows.append(f'if (PyObject_SetAttrString({obj}, "__class__", {obj}) < 0) goto failed;')
        namespace = type.__getattribute__(value, "__dict__") if class_object else _instance_dict(value)
        group = self.reachability.groups.get(id(value)) if self.reachability else None
        if group:
            method = self.string(group.method.encode())
            argument = "NULL"
            if group.snapshot:
                try:
                    if id(value) not in self.snapshot_cache:
                        self.snapshot_cache[id(value)] = vars(cls)[group.snapshot](value)
                    payload = self.snapshot_cache[id(value)]
                except Exception as exc:
                    raise StartupBindingError(f"resource snapshot failed for {cls.__qualname__}: {exc}") from exc
                if type(payload) is not bytes:
                    raise StartupBindingError("startup snapshot must return bytes")
                self.snapshot_sizes[id(value)] = len(payload)
                argument = f'"(O)", PyTuple_GET_ITEM(pool, {slot_for(payload)})'
            self.activations.append(
                f"value = PyObject_CallMethod(PyTuple_GET_ITEM(pool, {slot}), {method}, {argument}); "
                "if (!value) goto failed; Py_DECREF(value);"
            )
            for index, field in enumerate(group.fields):
                key = self.string(field.encode())
                self.activations.append(
                    f"value = PyObject_GetAttrString(PyTuple_GET_ITEM(pool, {slot}), {key}); "
                    "if (!value) goto failed; if (value == Py_None) { Py_DECREF(value); "
                    'PyErr_SetString(PyExc_RuntimeError, "startup resource was not initialized"); goto failed; } Py_DECREF(value);'
                )
                for previous in range(index):
                    other = self.string(group.fields[previous].encode())
                    expected = int(group.targets[previous] == group.targets[index])
                    self.activations.append(
                        f"{{ PyObject *obj = PyTuple_GET_ITEM(pool, {slot}); "
                        f"PyObject *a = PyObject_GetAttrString(obj, {key}); if (!a) goto failed; "
                        f"PyObject *b = PyObject_GetAttrString(obj, {other}); if (!b) {{ Py_DECREF(a); goto failed; }} "
                        f"int mismatch = (a == b) != {expected}; Py_DECREF(a); Py_DECREF(b); "
                        'if (mismatch) { PyErr_SetString(PyExc_RuntimeError, "startup resource alias changed"); goto failed; } }'
                    )
        omitted = self.reachability.retention.omitted.get(id(value), ()) if self.reachability else ()
        for name, item in namespace.items():
            if cls is _lru_cache_wrapper and name == "cache_parameters":
                continue
            if name in omitted:
                continue
            if group and name in group.fields:
                item = None
            if class_object and (
                name in {"__dict__", "__weakref__", "__slots__"}
                or type(item) is MemberDescriptorType and item.__objclass__ is value
                or issubclass(cls, abc.ABCMeta) and name == "_abc_impl"
            ):
                continue
            key = _ref(slot_for(name))
            if class_object and type(item) is FunctionType:
                fn = _ref(slot_for(item))
                rows.append(
                    f"value = PyInstanceMethod_New({fn}); if (!value) goto failed; "
                    f"status = write_native_type_attr({obj}, {key}, value); Py_DECREF(value); "
                    "if (status < 0) goto failed;"
                )
                continue
            setter = "write_native_type_attr" if class_object else "write_instance_dict"
            try:
                item_ref = _ref(slot_for(item))
            except ValueError as exc:
                raise StartupBindingError(f"attribute {name!r}: {exc}") from exc
            rows.append(f"if ({setter}({obj}, {key}, {item_ref}) < 0) goto failed;")
        if not class_object:
            for owner in cls.__mro__:
                for name, descriptor in vars(owner).items():
                    if type(descriptor) is not MemberDescriptorType:
                        continue
                    try:
                        item = descriptor.__get__(value, cls)
                    except AttributeError:
                        continue
                    owner_ref, key, item_ref = (_ref(slot_for(x)) for x in (owner, name, item))
                    rows.append(f"if (write_instance_slot({obj}, {owner_ref}, {key}, {item_ref}) < 0) goto failed;")
        return rows
