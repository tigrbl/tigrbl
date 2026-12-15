"""Emit direct C control flow from the lifted CPython 3.13 IR."""

import builtins
from collections import deque
import inspect
import struct
from pathlib import PosixPath, WindowsPath
import sys
from types import CellType, CodeType, FunctionType, MethodType

from .analysis import Analysis, context_key
from .demand import BodyDemand
from .interpreter import IdentityFlow
from .targets import CallTargets
from .code_units import NestedBody, local_layout, lower_units
from .ir import ReferenceKind
from .import_units import ExtensionUnit, MissingModule, read_unit
from .native_deps import NativeDependencyError
from .lower import lower_code
from .namespaces import GlobalWrites, captured_module, mutable_namespaces
from .namespace_linker import NamespaceLinker, private_module
from .native_diagnostics import NativeDiagnostics, NativePreflightError, UnsupportedNativeCode
from .resources import NativeResources
from .optimize import Payloads, fold_identities, fuse
from .reachability import Reachability
from .startup import StartupBindingError, StartupBindings, is_host_builtin, requires_frame
from .startup_order import order_startup, pool_reference


_BINARY = {
    0: "PyNumber_Add", 1: "PyNumber_And", 2: "PyNumber_FloorDivide",
    3: "PyNumber_Lshift", 4: "PyNumber_MatrixMultiply", 5: "PyNumber_Multiply",
    6: "PyNumber_Remainder", 7: "PyNumber_Or", 9: "PyNumber_Rshift",
    10: "PyNumber_Subtract", 11: "PyNumber_TrueDivide", 12: "PyNumber_Xor",
}


def _c_bytes(raw: bytes) -> str:
    return '"' + "".join(f"\\{byte:03o}" for byte in raw) + '"'


def _ref(instruction, kind):
    return next(ref.value for ref in instruction.references if ref.kind is kind)


def diagnostic_owner(fn):
    return fn.code if isinstance(fn, NestedBody) else fn


def body_name(fn):
    if isinstance(fn, NestedBody):
        return fn.code.co_qualname
    return f"{fn.__module__}.{fn.__qualname__}"


_BINARY.update({13 + i: name.replace("PyNumber_", "PyNumber_InPlace") for i, name in _BINARY.items()})
_UNARY = {
    "GET_ITER": "PyObject_GetIter",
    "UNARY_NEGATIVE": "PyNumber_Negative",
    "UNARY_INVERT": "PyNumber_Invert",
    "FORMAT_SIMPLE": "format_simple",
}
_CONVERSIONS = {1: "PyObject_Str", 2: "PyObject_Repr", 3: "PyObject_ASCII"}


class _Emitter:
    def __init__(self, entry, graph=None, resources=None, dependencies=None, diagnostics=None, reachability=None):
        self.functions = []
        self.demand = BodyDemand()
        self.direct_loads = set()
        self.variants = {}
        self.parameters = {}
        self.nested = {}
        self.namespaces = NamespaceLinker(self)
        self.imports = self.namespaces.slots
        self.module_site = None
        self.deferred = {}
        self.dependencies = dependencies
        self.extensions = set()
        self.source_units = {}
        self.owner_fields = {}
        self.writes = mutable_namespaces(graph) if graph is not None else {}
        self.symbols = {}
        self.constants = []
        self.owners = []
        self.constant_slots = {}
        self.runtime_slots = set()
        self.body_slots = []
        self.discovered = {} if graph is None else {id(node.value): node for node in graph.nodes}
        self.resources = resources if resources is not None else NativeResources()
        self.graph = graph
        self.diagnostics = diagnostics if diagnostics is not None else NativeDiagnostics(graph)
        for owner, key in self.diagnostics.module_writes:
            self.writes.setdefault(owner, GlobalWrites()).add(key)
        self.payloads = Payloads(self.diagnostics.analysis)
        if graph is not None:
            for protocol, path, detail in graph.dispatch_issues:
                node = graph.roots.get(f"inner:{protocol}:{path}:session", graph.roots["entry"])
                self.diagnostics.add("dispatch", graph.nodes[node].value, f"{protocol} {path}: {detail}")
        self.unbound = set()
        self.binding = set()
        self.reachability = reachability or (Reachability(graph) if graph is not None else None)
        self.analysis = Analysis(self.discovered, self.writes, self.reachability.host if self.reachability else {})
        if self.reachability:
            live = self.reachability.liveness.report()
            self.diagnostics.analysis.update({k: v for k, v in live.items() if type(v) is int})
            for index, issue in self.reachability.issues.items():
                self.diagnostics.add("resource", graph.nodes[index].value, issue)
        self.startup = StartupBindings(
            self.reserve, self.retain_function, _c_bytes, self.strongly_bound, dependencies, self.constructor_args, self.reachability,
            namespace_linker=self.namespaces,
        )
        self.startup.snapshot_cache = self.diagnostics.snapshot_cache
        self.function_slot(entry.__func__ if type(entry) is MethodType else entry, "entry")
        self.demand.origin = (0, None)
        self.receiver = self.runtime_slot(entry.__self__) if type(entry) is MethodType else None
        self.flow = (IdentityFlow(graph, self.reachability.host).run(entry)
                     if graph is not None else None)
        self.targets = (CallTargets(self.flow, self.writes, self.reachability.liveness)
                        if self.flow else None)

    def strongly_bound(self, value):
        if self.reachability is None or not self.reachability.owns(value):
            return False
        index = self.diagnostics.nodes.get(id(value))
        # Delay these relocations until the target has a slot. The carrier
        # can itself contain this weak reference, including as a dict key.
        for namespace, key in self.reachability.namespace_owners.get(index, ()):
            self.owner_fields[id(namespace), key] = (namespace, key, value)
        for namespace, key, carrier in self.reachability.carrier_owners.get(index, ()):
            self.owner_fields[id(namespace), key] = (namespace, key, self.graph.nodes[carrier].value)
        return True

    def reserve(self, value, expression):
        slot = self.constant_slots[id(value)] = len(self.constants)
        self.constants.append(expression)
        self.demand.pool[slot] = self.demand.origin
        self.owners.append(value)  # Hold identities even for transient code metadata tuples.
        return slot

    def constructor_args(self, value):
        node = self.discovered.get(id(value))
        if node is not None:
            for name, child in node.references:
                if name == "native_constructor_args":
                    return self.graph.nodes[child].value
        return None

    def constructor_containers(self, args):
        pending = [args]
        seen = set()
        containers = set()
        for value in pending:
            if id(value) in seen:
                continue
            seen.add(id(value))
            cls = type(value)
            if issubclass(cls, dict):
                containers.add(self.constant_slot(value))
                for key, item in dict.items(value):
                    pending.extend((key, item))
            elif cls in (tuple, list, set, frozenset):
                containers.add(self.constant_slot(value))
                pending.extend(value)
        return containers

    def retain_function(self, fn):
        slot = self.symbol_for(fn)
        self.demand.retain(slot)
        return slot

    def function_slot(self, fn, reason):
        slot = self.symbol_for(fn)
        self.demand.require(slot, reason)
        return slot

    def symbol_for(self, fn):
        if self.discovered and id(fn) not in self.discovered:
            if type(fn) is FunctionType:
                self.diagnostics.import_roots[f"callable:{fn.__qualname__}:{len(self.diagnostics.import_roots)}"] = fn
            raise UnsupportedNativeCode(f"function {fn.__qualname__} is outside the discovered callable graph")
        if fn not in self.symbols:
            self.symbols[fn] = len(self.functions)
            self.functions.append(fn)
        return self.symbols[fn]

    def constant_slot(self, value):
        key = id(value)
        if private_module(value):
            if self.module_site is not None:
                self.module_site.add(value)
            else:
                self.namespaces.escape(value, "stored outside a bounded namespace")
        if key in self.unbound:
            return 0
        if key in self.binding and key not in self.constant_slots:
            self.unbound.add(key)
            self.diagnostics.add("binding", value, f"allocation cycle for {type(value).__qualname__}")
            return 0
        if key in self.constant_slots:
            return self.constant_slots[key]
        self.binding.add(key)
        try:
            return self._constant_slot(value)
        except UnsupportedNativeCode as exc:
            self.unbound.add(key)
            kind = type(value)
            self.diagnostics.add("binding", value, f"{kind.__module__}.{kind.__qualname__}: {exc}")
            # Provisional operand for the diagnostic pass. It is never emitted.
            return 0
        finally:
            self.binding.remove(key)

    def metadata_code(self, code):
        """Preserve code stored as data. BIND_FUNCTION always links a native body."""
        numbers = (code.co_argcount, code.co_posonlyargcount, code.co_kwonlyargcount,
                   code.co_nlocals, code.co_stacksize, code.co_flags)
        fields = (code.co_code, code.co_consts, code.co_names, code.co_varnames,
                  code.co_freevars, code.co_cellvars, code.co_filename, code.co_name,
                  code.co_qualname, code.co_linetable, code.co_exceptiontable)
        refs = [pool_reference(self.constant_slot(field)) for field in fields]
        args = [*map(str, numbers), *refs[:9], str(code.co_firstlineno), *refs[9:]]
        return self.reserve(value=code, expression=(
            f"(PyObject *)PyUnstable_Code_NewWithPosOnlyArgs({', '.join(args)})"
        ))

    def _constant_slot(self, value):
        if value is vars(builtins):
            return self.reserve(value, 'resolve_host_symbol("builtins", "__dict__")')
        if self.reachability and id(value) in self.reachability.host:
            module, name = self.reachability.host[id(value)]
            return self.reserve(value, f"resolve_host_symbol({_c_bytes(module.encode())}, {_c_bytes(name.encode())})")
        if type(value) is CodeType:
            return self.metadata_code(value)
        if type(value) in (str, PosixPath, WindowsPath):
            resource = self.resources.aliases.get(str(value))
            if resource is not None:
                member = _c_bytes(resource.encode())
                return self.reserve(value, f"resource_path(resource_root, {member}, {int(type(value) is not str)})")
            if type(value) is not str:
                raise UnsupportedNativeCode(f"filesystem path {value!s} has no native resource binding")
        if type(value) is tuple:
            slots = [self.constant_slot(item) for item in value]
            args = "".join(f", {pool_reference(slot)}" for slot in slots)
            expression = f"PyTuple_Pack({len(slots)}{args})"
        elif value is None:
            expression = "Py_NewRef(Py_None)"
        elif value is Ellipsis:
            expression = "Py_NewRef(Py_Ellipsis)"
        elif value is NotImplemented:
            expression = "Py_NewRef(Py_NotImplemented)"
        elif type(value) is bool:
            expression = f"PyBool_FromLong({int(value)})"
        elif type(value) is int:
            expression = f'PyLong_FromString("{value:x}", NULL, 16)'
        elif type(value) is float:
            expression = f"PyFloat_FromDouble(PyFloat_Unpack8({_c_bytes(struct.pack('<d', value))}, 1))"
        elif type(value) is bytes:
            label, data = self.payloads.add(value)
            expression = f"unpack_bytes({label}, {len(data)}, {len(value)})"
        elif type(value) is str:
            raw = value.encode("utf-8", "surrogatepass")
            expression = f'PyUnicode_DecodeUTF8({_c_bytes(raw)}, {len(raw)}, "surrogatepass")'
        else:
            try:
                return self.startup.bind(value, self.constant_slot)
            except StartupBindingError as exc:
                raise UnsupportedNativeCode(str(exc)) from exc
        return self.reserve(value, expression)

    def load_constant(self, value):
        return f"PUSH(Py_NewRef(PyTuple_GET_ITEM(pool, {self.runtime_slot(value)})));"

    def runtime_slot(self, value):
        slot = self.constant_slot(value)
        self.runtime_slots.add(slot)
        if self.diagnostics.active_symbol is not None:
            self.body_slots[self.diagnostics.active_symbol].add(slot)
        return slot

    def load_linked_value(self, value):
        if self.reachability and id(value) in self.reachability.host:
            return self.load_constant(value)
        if type(value) is FunctionType:
            reason = "call" if self.demand.origin[1] in self.direct_loads else "function value"
            slot = self.function_slot(value, reason)
            return f'PUSH(PyObject_GetAttrString(f->module, "body_{slot}"));'
        return self.load_constant(value)

    def allocate_namespace(self, token, name):
        label = name if type(name) is str else "<anonymous>"
        slot = self.reserve(token, f"PyModule_New({_c_bytes(label.encode())})")
        self.runtime_slots.add(slot)
        return slot

    def namespace_slot(self, namespace, fields):
        return self.namespaces.slot(namespace, fields)

    def mutable_global(self, fn, instruction):
        namespace = fn.__globals__
        name = _ref(instruction, ReferenceKind.NAME)
        fields = [(name, namespace[name])] if name in namespace else []
        slot = self.namespace_slot(namespace, fields)
        mapping = f"PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot}))"
        key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})"
        if instruction.opcode == "STORE_GLOBAL":
            return (f"value = pop(f); condition = PyDict_SetItem({mapping}, {key}, value); "
                    "Py_DECREF(value); if (condition < 0) goto error;")
        if instruction.opcode == "DELETE_GLOBAL":
            return f"if (delete_global({mapping}, {key}) < 0) goto error;"
        fallback = "NULL"
        suffix = " STACK[f->sp++] = NULL;" if instruction.operand & 1 else ""
        if name in fn.__builtins__:
            builtin = fn.__builtins__[name]
            if instruction.opcode == "LOAD_EXPLICIT_BUILTIN" and builtin is vars(builtins).get(name):
                return (f'value = native_builtin("{name}"); if (!value) goto error; '
                        f'result = read_global({mapping}, {key}, value); Py_DECREF(value); PUSH(result);{suffix}')
            if requires_frame(name, builtin):
                raise UnsupportedNativeCode(f"unlinked global {name!r}")
            fallback = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(builtin)})"
        return f"PUSH(read_global({mapping}, {key}, {fallback}));{suffix}"

    def load_global(self, fn, instruction):
        name = _ref(instruction, ReferenceKind.NAME)
        if name in fn.__globals__:
            value = fn.__globals__[name]
        elif name in fn.__builtins__ and (is_host_builtin(fn.__builtins__[name]) or fn.__builtins__[name] is NotImplemented or fn.__builtins__[name] is Ellipsis):
            value = fn.__builtins__[name]
        else:
            if name not in fn.__builtins__ and type(fn.__globals__) is dict:
                # Missing runtime names raise at the use site, inside the active handler.
                return self.mutable_global(fn, instruction)
            raise UnsupportedNativeCode(f"unlinked global {name!r}")
        code = self.load_linked_value(value)
        return code + (" STACK[f->sp++] = NULL;" if instruction.operand & 1 else "")

    def unit_call(self, name):
        if name not in self.deferred:
            units = self.diagnostics.import_units
            if name not in units:
                try:
                    units[name] = read_unit(name, units)
                except ExtensionUnit as extension:
                    if self.dependencies is None:
                        raise UnsupportedNativeCode(f"import {name!r} requires native dependency storage")
                    try:
                        self.dependencies.defer(name, extension.args[0])
                    except NativeDependencyError as exc:
                        raise UnsupportedNativeCode(str(exc)) from exc
                    self.extensions.add(name)
                    return f"load_extension(f, {_c_bytes(name.encode())})"
            unit = units[name]
            ns = unit.namespace
            self.source_units[id(ns)] = unit
            writes = self.writes.setdefault(id(ns), GlobalWrites())
            writes.update(unit.writes)
            writes.dynamic |= unit.writes.dynamic
            slot = self.namespace_slot(ns, ns.items())
            body = NestedBody(unit.code, ns, vars(builtins))
            symbol = self.symbols[body] = len(self.functions)
            self.functions.append(body)
            self.deferred[name] = slot, symbol, len(self.deferred), unit
            self.diagnostics.analysis["native_module_initializers"] += 1
        slot, symbol, index, unit = self.deferred[name]
        self.demand.require(symbol, "initializer")
        package = self.runtime_slot(unit.namespace["__package__"])
        label = self.runtime_slot(name)
        return (f"initialize_unit(f, &methods[{1 + symbol}], "
                f"PyTuple_GET_ITEM(pool, {slot}), PyTuple_GET_ITEM(pool, {label}), "
                f"PyTuple_GET_ITEM(pool, {package}), PyTuple_GET_ITEM(pool, {self.runtime_slot(unit.namespace['__file__'])}), "
                f"&((State *)PyModule_GetState(f->module))->imports[{index}])")

    def deferred_import(self, name, fields, *, root=False, consume=True):
        rows = ["drop(f, 2);"] if consume else []
        parts = name.split(".")
        parents = {}
        try:
            for depth in range(1, len(parts) + 1):
                prefix = ".".join(parts[:depth])
                if prefix in sys.modules:
                    if root:
                        module = captured_module(prefix)
                        if module is None or "__path__" not in vars(module):
                            raise UnsupportedNativeCode(f"import {name!r} has an unresolved parent")
                        parents[prefix] = self.namespace_slot(vars(module), ())
                        if depth == 1:
                            # A dotted import with no alias returns the root,
                            # whose later uses may demand unrelated attributes.
                            self.namespaces.bind(module)
                            self.module_site.add(module)
                        if depth > 1:
                            parent = prefix.rpartition(".")[0]
                            key = parts[depth - 1]
                            ns = vars(captured_module(parent))
                            if ns.get(key) is not module:
                                raise UnsupportedNativeCode(f"import {name!r} has an unstable package alias")
                            # Initialize the captured alias once. Re-importing a
                            # loaded parent must not overwrite later mutations.
                            self.namespace_slot(ns, [(key, module)])
                    continue
                call = self.unit_call(prefix)
                if prefix in self.extensions:
                    if prefix != name or root:
                        raise UnsupportedNativeCode(f"extension {prefix!r} is not a package")
                    rows.append(f"PUSH({call});")
                    parent = prefix.rpartition(".")[0]
                    if parent in self.deferred:
                        owner = self.deferred[parent][0]
                        rows.append(f"if (PyModule_AddObjectRef(PyTuple_GET_ITEM(pool, {owner}), "
                                    f"{_c_bytes(parts[-1].encode())}, peek(f, 1)) < 0) goto error;")
                    return " ".join(rows)
                rows.append(f"value = {call}; if (!value) goto error; Py_DECREF(value);")
                parent = prefix.rpartition(".")[0]
                parents[prefix] = self.deferred[prefix][0]
                if parent in parents:
                    owner = parents[parent]
                    rows.append(f"if (PyModule_AddObjectRef(PyTuple_GET_ITEM(pool, {owner}), "
                                f"{_c_bytes(parts[depth - 1].encode())}, PyTuple_GET_ITEM(pool, "
                                f"{self.deferred[prefix][0]})) < 0) goto error;")
            slot, _, _, unit = self.deferred[name]
            if root:
                slot = parents[parts[0]]
            for key in fields or ():
                if key == "*" or key in unit.writes:
                    continue
                if unit.search_path is None or "__getattr__" in unit.writes or not key.isidentifier():
                    raise UnsupportedNativeCode(f"import {name!r} needs dynamic export {key!r}")
                call = self.unit_call(name + "." + key)
                rows.append(f"value = {call}; if (!value) goto error; "
                            f"condition = PyModule_AddObjectRef(PyTuple_GET_ITEM(pool, {slot}), "
                            f"{_c_bytes(key.encode())}, value); Py_DECREF(value); if (condition < 0) goto error;")
        except MissingModule as exc:
            missing = exc.args[0]
            if missing != name and not name.startswith(missing + "."):
                raise UnsupportedNativeCode(f"import {name!r} needs export {missing!r}") from exc
            self.diagnostics.analysis["missing_imports"] += 1
            rows.append(f"missing_module(PyTuple_GET_ITEM(pool, {self.runtime_slot(missing)})); goto error;")
            return " ".join(rows)
        rows.append(f"PUSH(Py_NewRef(PyTuple_GET_ITEM(pool, {slot})));")
        return " ".join(rows)

    def variant_slot(self, target, arguments):
        key = context_key(target, arguments)
        if key not in self.variants:
            slot = self.variants[key] = len(self.functions)
            self.functions.append(target)
            self.parameters[slot] = arguments
            self.diagnostics.analysis["specialized_calls"] += 1
        self.demand.require(self.variants[key], "call")
        return self.variants[key]

    def emit_instruction(self, fn, instruction, following, coroutine):
        op, arg, target = instruction.opcode, instruction.operand or 0, instruction.target
        onward = (following,)
        if op in {"RESUME", "NOP", "EXTENDED_ARG", "COPY_FREE_VARS"}:
            return "", onward, None
        if op == "CAPTURED_GLOBALS":
            owner = captured_module(fn.__globals__["__name__"])
            slot = self.namespaces.bind(owner)
            self.namespaces.escape(owner, "globals mapping retained")
            self.diagnostics.analysis["captured_globals"] += 1
            return f"PUSH(global_store_mapping(PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot}))));", onward, None
        if op in ("GLOBAL_STORE_MAPPING", "MODULE_GLOBALS"):
            slot = self.namespace_slot(fn.__globals__, ())
            self.diagnostics.analysis["global_mapping_stores" if op == "GLOBAL_STORE_MAPPING" else "module_globals"] += 1
            return f"PUSH(global_store_mapping(PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot}))));", onward, None
        if op in ("GLOBAL_ITEM", "GLOBAL_MAPPING"):
            key = _ref(instruction, ReferenceKind.CONSTANT)
            ns = fn.__globals__
            slot = self.namespace_slot(ns, [(key, ns[key])] if key in ns else [])
            if op == "GLOBAL_MAPPING":
                return f"PUSH(Py_NewRef(PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot}))));", onward, None
            return (f"PUSH(PyObject_GetItem(PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot})), "
                    f"PyTuple_GET_ITEM(pool, {self.runtime_slot(key)})));", onward, None)
        if op in ("FRAME_LOCALS", "MUTABLE_LOCALS", "STATIC_BODY", "SELECT_BODY", "FRAME_SUPER"):
            code = fn.__code__
            layout = local_layout(code)
            if op == "FRAME_SUPER":
                index = len(layout) - len(code.co_freevars) + code.co_freevars.index("__class__")
                return f"PUSH(frame_super(f, {index}, {int(layout[0] in code.co_cellvars)}));", onward, None
            cells = bytes(name in code.co_freevars or name in code.co_cellvars for name in layout)
            names = tuple(None if name.startswith(".") else name for name in layout)
            snapshot = (f"snapshot_locals(f, PyTuple_GET_ITEM(pool, {self.runtime_slot(names)}), "
                        f"PyTuple_GET_ITEM(pool, {self.runtime_slot(cells)}))")
            if op == "FRAME_LOCALS":
                return f"PUSH({snapshot});", onward, None
            if op == "MUTABLE_LOCALS":
                slot = self.namespace_slot(fn.__globals__, ())
                mapping = f"PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot}))"
                return (f'value = PyDict_GetItemString({mapping}, "locals"); '
                        f'PUSH(value ? PyObject_CallNoArgs(value) : {snapshot});', onward, None)
            generated = _ref(instruction, ReferenceKind.CONSTANT)
            index, choices = generated if op == "SELECT_BODY" else (None, ((None, generated),))
            rows = []
            for source, unit in choices:
                body = NestedBody(unit, fn.__globals__, fn.__builtins__)
                slot = self.symbols[body] = len(self.functions)
                self.functions.append(body)
                self.demand.require(slot, "generated call")
                self.diagnostics.analysis["specialized_bodies"] += 1
                call = f"result = call_static_body(f, &methods[{1 + slot}], value);"
                if index is not None:
                    key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(source)})"
                    call = f"if (PyUnicode_Compare(f->values[{index}], {key}) == 0) {call}"
                rows.append(call)
            if index is not None:
                rows.append(' { result = NULL; PyErr_SetString(PyExc_RuntimeError, "unlinked generated body"); }')
                self.diagnostics.analysis["bounded_generated_calls"] += 1
            return (f"value = {snapshot}; if (!value) goto error; "
                    + " else ".join(rows) +
                    "Py_DECREF(value); PUSH(result);", onward, None)
        if op == "LOAD_BUILD_CLASS":
            if fn.__builtins__.get("__build_class__") is not builtins.__build_class__:
                raise UnsupportedNativeCode("custom class builder requires binding")
            return "PUSH(PyCFunction_NewEx(&class_builder, f->module, NULL));", onward, None
        if op == "SETUP_ANNOTATIONS":
            if not isinstance(fn, NestedBody) or fn.code.co_flags & inspect.CO_OPTIMIZED:
                raise UnsupportedNativeCode("annotations require an explicit namespace")
            return "if (ensure_annotations(f->namespace) < 0) goto error;", onward, None
        if op == "CALL_INTRINSIC_1" and arg == 2 and id(fn.__globals__) in self.source_units:
            self.diagnostics.analysis["wildcard_imports"] += 1
            return ("value = pop(f); condition = import_exports(f->namespace, value); Py_DECREF(value); "
                    "if (condition < 0) goto error; PUSH(Py_NewRef(Py_None));", onward, None)
        if op in {"LOAD_NAME", "STORE_NAME", "LOAD_LOCALS", "LOAD_FROM_DICT_OR_DEREF", "DELETE_NAME"}:
            if not isinstance(fn, NestedBody) or fn.code.co_flags & inspect.CO_OPTIMIZED:
                raise UnsupportedNativeCode(f"{op} requires an explicit namespace")
            if op == "LOAD_LOCALS":
                return "PUSH(Py_NewRef(f->namespace));", onward, None
            name = instruction.references[0].value
            key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})"
            if op == "DELETE_NAME":
                return f"if (delete_local_name(f->namespace, {key}) < 0) goto error;", onward, None
            if op == "STORE_NAME":
                return (f"value = pop(f); condition = PyObject_SetItem(f->namespace, {key}, value); "
                        "Py_DECREF(value); if (condition < 0) goto error;", onward, None)
            if op == "LOAD_FROM_DICT_OR_DEREF":
                return (f"value = pop(f); result = read_class_name(value, {key}, NULL, f->values[{arg}]); "
                        "Py_DECREF(value); PUSH(result);", onward, None)
            if id(fn.__globals__) in self.source_units:
                slot = self.namespace_slot(fn.__globals__, ())
                fallback = "NULL"
                if name in fn.__builtins__ and name not in fn.__globals__:
                    obj = fn.__builtins__[name]
                    if not is_host_builtin(obj) and obj is not Ellipsis and obj is not NotImplemented:
                        raise UnsupportedNativeCode(f"unlinked module builtin {name!r}")
                    fallback = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(obj)})"
                return (f"PUSH(read_module_name(f->namespace, PyModule_GetDict(PyTuple_GET_ITEM(pool, {slot})), "
                        f"{key}, {fallback}));", onward, None)
            fallback = "NULL"
            if name in fn.__globals__ or name in fn.__builtins__:
                obj = fn.__globals__[name] if name in fn.__globals__ else fn.__builtins__[name]
                fallback = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(obj)})"
            return f"PUSH(read_class_name(f->namespace, {key}, {fallback}, NULL));", onward, None
        if op == "BIND_FUNCTION":
            code, attrs = (ref.value for ref in instruction.references)
            key = (id(code), id(fn.__globals__), id(fn.__builtins__))
            if key not in self.nested:
                source = self.source_units.get(id(fn.__globals__))
                if self.discovered and id(code) not in self.discovered and not (source and id(code) in source.bodies):
                    raise UnsupportedNativeCode("nested code outside captured graph")
                body = NestedBody(code, fn.__globals__, fn.__builtins__)
                self.nested[key] = self.symbols[body] = len(self.functions)
                self.functions.append(body)
            self.demand.require(self.nested[key], "nested function")
            layout = sum(bit << (4 * i) for i, bit in enumerate(attrs))
            doc = code.co_consts[0] if code.co_consts and type(code.co_consts[0]) is str else None
            metadata = (code.co_name, code.co_qualname, fn.__globals__.get("__name__"), doc)
            fields = ", ".join(f"PyTuple_GET_ITEM(pool, {self.runtime_slot(v)})" for v in metadata)
            return f"PUSH(bind_nested(f, &methods[{1 + self.nested[key]}], {layout}, {fields}));", onward, None
        if op == "MAKE_CELL":
            return f"value = PyCell_New(f->values[{arg}]); if (!value) goto error; Py_XSETREF(f->values[{arg}], value);", onward, None
        if op == "LOAD_FAST_AND_CLEAR":
            return f"STACK[f->sp++] = f->values[{arg}]; f->values[{arg}] = NULL;", onward, None
        if op in {"LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_LOAD_FAST", "STORE_FAST_LOAD_FAST"}:
            loads = []
            indices = (arg,)
            refs = instruction.references
            if op == "STORE_FAST_LOAD_FAST":
                loads.append(f"Py_XSETREF(f->values[{arg >> 4}], pop(f));")
                indices, refs = (arg & 15,), refs[1:]
            elif op == "LOAD_FAST_LOAD_FAST":
                indices = (arg >> 4, arg & 15)
            for index, ref in zip(indices, refs, strict=True):
                name = _c_bytes(ref.value.encode())
                loads.append(f'''
    if (!f->values[{index}]) {{
        PyErr_Format(PyExc_UnboundLocalError, "local variable '%s' is unbound", {name});
        goto error;
    }}
    PUSH(Py_NewRef(f->values[{index}]));''')
            return "".join(loads), onward, None
        if op == "STORE_FAST":
            return f"Py_XSETREF(f->values[{arg}], pop(f));", onward, None
        if op == "STORE_FAST_STORE_FAST":
            return f"Py_XSETREF(f->values[{arg >> 4}], pop(f)); Py_XSETREF(f->values[{arg & 15}], pop(f));", onward, None
        if op == "DELETE_FAST":
            return f"Py_CLEAR(f->values[{arg}]);", onward, None
        if op == "LOAD_CONST":
            if type(_ref(instruction, ReferenceKind.CONSTANT)) is CodeType:
                raise UnsupportedNativeCode("code literal requires native binding")
            return self.load_constant(_ref(instruction, ReferenceKind.CONSTANT)), onward, None
        if op == "CODE_METADATA":
            template = _ref(instruction, ReferenceKind.CONSTANT)
            slot = self.runtime_slot(template)
            self.diagnostics.analysis["compiled_metadata"] += 1
            return (f'PUSH(PyObject_CallMethod(PyTuple_GET_ITEM(pool, {slot}), "replace", NULL));',
                    onward, None)
        if op in ("LOAD_GLOBAL", "LOAD_EXPLICIT_BUILTIN", "STORE_GLOBAL", "DELETE_GLOBAL"):
            name = _ref(instruction, ReferenceKind.NAME)
            if name in self.writes.get(id(fn.__globals__), ()):
                return self.mutable_global(fn, instruction), onward, None
        if op == "LOAD_EXPLICIT_BUILTIN":
            name = _ref(instruction, ReferenceKind.NAME)
            if fn.__globals__.get(name, fn.__builtins__.get(name)) is vars(builtins)[name]:
                suffix = " STACK[f->sp++] = NULL;" if arg & 1 else ""
                return f'PUSH(native_builtin("{name}"));{suffix}', onward, None
            return self.load_global(fn, instruction), onward, None
        if op == "LOAD_GLOBAL":
            return self.load_global(fn, instruction), onward, None
        if op in {"LOAD_DEREF", "STORE_DEREF", "DELETE_DEREF"}:
            name = _ref(instruction, ReferenceKind.CLOSURE)
            reference = f"f->values[{arg}]"
            if op == "LOAD_DEREF":
                return f"PUSH(load_cell({reference}, {_c_bytes(name.encode())}));", onward, None
            if op == "DELETE_DEREF":
                return f"if (PyCell_Set({reference}, NULL) < 0) goto error;", onward, None
            return f"value = pop(f); condition = PyCell_Set({reference}, value); Py_DECREF(value); if (condition < 0) goto error;", onward, None
        if op == "LOAD_SUPER_ATTR":
            name = _ref(instruction, ReferenceKind.NAME)
            suffix = " STACK[f->sp++] = NULL;" if arg & 1 else ""
            return f"PUSH(super_attr(f, PyTuple_GET_ITEM(pool, {self.runtime_slot(name)}), {arg & 2}));{suffix}", onward, None
        if op == "DELETE_ATTR":
            slot = self.runtime_slot(_ref(instruction, ReferenceKind.NAME))
            return f"value = pop(f); condition = PyObject_DelAttr(value, PyTuple_GET_ITEM(pool, {slot})); Py_DECREF(value); if (condition < 0) goto error;", onward, None
        if op == "DELETE_SUBSCR":
            return "value = pop(f); result = pop(f); condition = PyObject_DelItem(result, value); Py_DECREF(value); Py_DECREF(result); if (condition < 0) goto error;", onward, None
        if op in {"BUILD_SLICE", "BINARY_SLICE", "STORE_SLICE"}:
            count = arg if op == "BUILD_SLICE" else 2
            action = {"BUILD_SLICE": "", "BINARY_SLICE": " PUSH(binary(f, PyObject_GetItem));",
                      "STORE_SLICE": " if (write_item(f) < 0) goto error;"}[op]
            return f"PUSH(make_slice(f, {count}));{action}", onward, None
        if op == "CALL_INTRINSIC_1" and arg in (5, 6):
            func = "PyNumber_Positive" if arg == 5 else "PyList_AsTuple"
            return f"value = pop(f); result = {func}(value); Py_DECREF(value); PUSH(result);", onward, None
        if op in {"LOAD_ATTR", "STORE_ATTR"}:
            name = _ref(instruction, ReferenceKind.NAME)
            key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})"
            if op == "STORE_ATTR":
                return f"if (write_attr(f, {key}) < 0) goto error;", onward, None
            suffix = " STACK[f->sp++] = NULL;" if arg & 1 else ""
            return f"PUSH(read_attr(f, {key}));{suffix}", onward, None
        if op in _UNARY or (op == "CONVERT_VALUE" and arg in _CONVERSIONS):
            func = _UNARY.get(op) or _CONVERSIONS[arg]
            return f"value = pop(f); result = {func}(value); Py_DECREF(value); PUSH(result);", onward, None
        if op == "FORMAT_WITH_SPEC":
            return "PUSH(binary(f, PyObject_Format));", onward, None
        if op == "BUILD_STRING":
            return f"PUSH(join_strings(f, {arg}));", onward, None
        if op == "FOR_ITER":
            return f"""
    value = PyIter_Next(peek(f, 1));
    if (!value) {{
        if (PyErr_Occurred()) goto error;
        STACK[f->sp++] = NULL;
        goto at_{target};
    }}
    PUSH(value);""", (following, target), None
        if op == "END_FOR":
            return "drop(f, 1);", onward, None
        if op == "CONTAINS_OP":
            return f"condition = contains_item(f); if (condition < 0) goto error; PUSH(PyBool_FromLong(condition ^ {arg}));", onward, None
        if op == "UNARY_NOT":
            return "condition = truth(f, 0); if (condition < 0) goto error; PUSH(PyBool_FromLong(!condition));", onward, None
        if op == "BUILD_SET":
            return f"PUSH(build_set(f, {arg}));", onward, None
        if op in {"LIST_APPEND", "SET_ADD", "LIST_EXTEND", "SET_UPDATE", "DICT_UPDATE", "DICT_MERGE"}:
            func = {"LIST_APPEND": "PyList_Append", "SET_ADD": "PySet_Add", "LIST_EXTEND": "PyList_Extend",
                    "SET_UPDATE": "set_update", "DICT_UPDATE": "PyDict_Update", "DICT_MERGE": "merge_keywords"}[op]
            return f"value = pop(f); condition = {func}(peek(f, {arg}), value); Py_DECREF(value); if (condition < 0) goto error;", onward, None
        if op == "MAP_ADD":
            return f"value = pop(f); result = pop(f); condition = PyDict_SetItem(peek(f, {arg}), result, value); Py_DECREF(result); Py_DECREF(value); if (condition < 0) goto error;", onward, None
        if op == "CALL_FUNCTION_EX":
            return f"PUSH(call_expanded(f, {arg & 1}));", onward, None
        if op == "LOAD_ASSERTION_ERROR":
            return "PUSH(Py_NewRef(PyExc_AssertionError));", onward, None
        if op == "PUSH_NULL":
            return "STACK[f->sp++] = NULL;", onward, None
        if op == "POP_TOP":
            return "drop(f, 1);", onward, None
        if op == "COPY":
            return f"value = peek(f, {arg}); STACK[f->sp++] = Py_XNewRef(value);", onward, None
        if op == "SWAP":
            return f"value = peek(f, 1); STACK[f->sp - 1] = peek(f, {arg}); STACK[f->sp - {arg}] = value;", onward, None
        if op in {"BEFORE_WITH", "BEFORE_ASYNC_WITH"}:
            return f"if (enter_manager(f, {int(op == 'BEFORE_ASYNC_WITH')}) < 0) goto error;", onward, None
        if op == "WITH_EXCEPT_START":
            return "PUSH(exit_manager(f));", onward, None
        if op == "LOAD_LINKED_ATTRIBUTE":
            owner, key, target = _ref(instruction, ReferenceKind.CONSTANT)
            if id(target) not in self.discovered:
                raise UnsupportedNativeCode("module attribute outside captured graph")
            suffix = " STACK[f->sp++] = NULL;" if arg & 1 else ""
            if key in self.writes.get(id(vars(owner)), ()):
                slot = self.namespace_slot(vars(owner), [(key, target)])
                return f"PUSH(PyObject_GetAttrString(PyTuple_GET_ITEM(pool, {slot}), {_c_bytes(key.encode())}));{suffix}", onward, None
            return self.load_linked_value(target) + suffix, onward, None
        if op == "SELECT_NAMESPACE":
            index, projections = _ref(instruction, ReferenceKind.CONSTANT)
            # A target can first become known after propagating arguments
            # through several calls. Send new objects through normal capture
            # and ownership analysis before attempting to link the import.
            missing = {}
            for _, (module, fields) in projections:
                for key, item in (("", module), *fields):
                    if id(item) not in self.discovered:
                        missing[f"projection:{module.__name__}:{key}"] = item
            if missing:
                self.diagnostics.import_roots.update(missing)
                raise UnsupportedNativeCode("import projection requires graph expansion")
            rows = []
            for name, (module, fields) in projections:
                slot = self.namespace_slot(vars(module), fields)
                value = f"PyTuple_GET_ITEM(pool, {slot})"
                if len(projections) == 1:
                    return f"PUSH(Py_NewRef({value}));", onward, None
                key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})"
                rows.append(f"if (PyUnicode_Compare(f->values[{index}], {key}) == 0) result = {value};")
            self.diagnostics.analysis["bounded_imports"] += 1
            return ("result = NULL; " + " else ".join(rows)
                    + ' if (!result) { PyErr_SetString(PyExc_ImportError, "unlinked target"); goto error; }'
                    + " PUSH(Py_NewRef(result));", onward, None)
        if op == "IMPORT_CHILDREN":
            owner, fields, children = _ref(instruction, ReferenceKind.CONSTANT)
            if id(owner) not in self.discovered or any(id(item) not in self.discovered for _, item in fields):
                raise UnsupportedNativeCode(f"import {owner.__name__!r} outside captured graph")
            slot = self.namespace_slot(vars(owner), fields)
            parent = f"PyTuple_GET_ITEM(pool, {slot})"
            rows = ["drop(f, 2);"]
            for key in children:
                try:
                    call = self.unit_call(owner.__name__ + "." + key)
                except MissingModule:
                    # IMPORT_FROM will raise ImportError for the missing member.
                    continue
                attr = _c_bytes(key.encode())
                rows.append(f"if (!PyDict_GetItemString(PyModule_GetDict({parent}), {attr})) {{ "
                            f"value = {call}; if (!value) goto error; "
                            f"condition = PyModule_AddObjectRef({parent}, {attr}, value); "
                            "Py_DECREF(value); if (condition < 0) goto error; }")
            rows.append(f"PUSH(Py_NewRef({parent}));")
            return " ".join(rows), onward, None
        if op == "IMPORT_OBJECT":
            module = _ref(instruction, ReferenceKind.CONSTANT)
            self.diagnostics.analysis["linked_module_objects"] += 1
            return "drop(f, 2); " + self.load_constant(module), onward, None
        if op in {"IMPORT_CAPTURED", "LOAD_NAMESPACE"}:
            name = _ref(instruction, ReferenceKind.NAME)
            owner, fields = _ref(instruction, ReferenceKind.CONSTANT)
            if id(owner) not in self.discovered or any(id(item) not in self.discovered for _, item in fields):
                raise UnsupportedNativeCode(f"import {name!r} outside captured graph")
            # Projected namespaces are private and must never escape.
            slot = self.namespace_slot(vars(owner), fields)
            drop = "drop(f, 2);" if op == "IMPORT_CAPTURED" else ""
            return f"{drop} PUSH(Py_NewRef(PyTuple_GET_ITEM(pool, {slot})));", onward, None
        if op == "CALL_IMPORT":
            name, fields = _ref(instruction, ReferenceKind.CONSTANT)
            return self.deferred_import(name, fields, consume=False), onward, None
        if op in ("IMPORT_TREE", "IMPORT_DOTTED"):
            return self.deferred_import(_ref(instruction, ReferenceKind.CONSTANT), (),
                                        root=True, consume=op == "IMPORT_DOTTED"), onward, None
        if op == "IMPORT_DEFERRED":
            return self.deferred_import(_ref(instruction, ReferenceKind.NAME),
                                        _ref(instruction, ReferenceKind.CONSTANT)), onward, None
        if op == "IMPORT_NAME":
            name = _ref(instruction, ReferenceKind.NAME)
            raise UnsupportedNativeCode(f"import {name!r} requires a resolved loader or bounded module reads")
        if op == "HOST_IMPORT":
            name = _ref(instruction, ReferenceKind.CONSTANT)
            key = f"PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})"
            return f"PUSH(PyImport_ImportModuleLevelObject({key}, NULL, NULL, NULL, 0));", onward, None
        if op == "IMPORT_ABSOLUTE":
            name = _ref(instruction, ReferenceKind.NAME)
            if name.partition(".")[0] not in sys.stdlib_module_names:
                raise UnsupportedNativeCode(f"import {name!r} requires a linked namespace")
            return f"PUSH(host_import(f, PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})));", onward, None
        if op == "IMPORT_LAZY_MEMBER":
            name = _ref(instruction, ReferenceKind.NAME)
            hook = _ref(instruction, ReferenceKind.CONSTANT)
            if id(hook) not in self.discovered:
                raise UnsupportedNativeCode("lazy import hook outside captured graph")
            symbol = self.variant_slot(hook, {0: name})
            return (f'PUSH(import_member_with_hook(f->module, peek(f, 1), '
                    f'PyTuple_GET_ITEM(pool, {self.runtime_slot(name)}), "body_{symbol}"));', onward, None)
        if op == "IMPORT_FROM":
            name = _ref(instruction, ReferenceKind.NAME)
            return f"PUSH(import_member(peek(f, 1), PyTuple_GET_ITEM(pool, {self.runtime_slot(name)})));", onward, None
        if op == "PUSH_EXC_INFO":
            return "push_exc_info(f);", onward, None
        if op == "POP_EXCEPT":
            return "pop_except(f);", onward, None
        if op == "CHECK_EXC_MATCH":
            return "value = pop(f); result = check_exc_match(peek(f, 1), value); Py_DECREF(value); PUSH(result);", onward, None
        if op == "RAISE_VARARGS":
            return f"raise_native(f, {arg}); goto error;", (), None
        if op == "RERAISE":
            return "PyErr_SetRaisedException(pop(f)); goto error;", (), None
        if op in {"CALL", "CALL_KW"}:
            return f"PUSH(call(f, {arg}, {int(op == 'CALL_KW')}));", onward, None
        if op == "BINARY_SUBSCR":
            return "PUSH(binary(f, PyObject_GetItem));", onward, None
        if op == "STORE_SUBSCR":
            return "if (write_item(f) < 0) goto error;", onward, None
        if op == "BINARY_OP" and arg in (8, 21):
            power = "PyNumber_Power" if arg == 8 else "PyNumber_InPlacePower"
            return (f"value = pop(f); result = pop(f); PyObject *power_{instruction.offset} = {power}(result, value, Py_None); "
                    f"Py_DECREF(value); Py_DECREF(result); PUSH(power_{instruction.offset});", onward, None)
        if op == "BINARY_OP" and arg in _BINARY:
            return f"PUSH(binary(f, {_BINARY[arg]}));", onward, None
        if op == "COMPARE_OP":
            compare = f"PUSH(compare(f, {arg >> 5}));"
            if arg & 16:
                compare += " if (truth(f, 1) < 0) goto error;"
            return compare, onward, None
        if op == "STATIC_IDENTITY":
            return f"PUSH(PyBool_FromLong({arg}));", onward, None
        if op == "IS_OP":
            return f"value = pop(f); result = pop(f); condition = (value == result) ^ {arg}; Py_DECREF(value); Py_DECREF(result); PUSH(PyBool_FromLong(condition));", onward, None
        if op == "TO_BOOL":
            return "if (truth(f, 1) < 0) goto error;", onward, None
        if op in {"POP_JUMP_IF_TRUE", "POP_JUMP_IF_FALSE"}:
            compare = "condition" if op.endswith("TRUE") else "!condition"
            return f"condition = truth(f, 0); if (condition < 0) goto error; if ({compare}) goto at_{target};", (following, target), None
        if op in {"POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}:
            compare = "==" if op == "POP_JUMP_IF_NONE" else "!="
            return (
                f"value = pop(f); condition = value {compare} Py_None; Py_DECREF(value); "
                f"if (condition) goto at_{target};", (following, target), None
            )
        if op in {"JUMP", "JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}:
            return f"goto at_{target};", (), target
        if op in {"BUILD_MAP", "BUILD_CONST_KEY_MAP"}:
            return f"PUSH(mapping(f, {arg}, {int(op == 'BUILD_CONST_KEY_MAP')}));", onward, None
        if op in {"BUILD_LIST", "BUILD_TUPLE"}:
            return f"PUSH(sequence(f, {arg}, {int(op == 'BUILD_LIST')}));", onward, None
        if op == "UNPACK_EX":
            return f"if (unpack_extended(f, {arg & 255}, {arg >> 8}) < 0) goto error;", onward, None
        if op == "UNPACK_SEQUENCE":
            return f"if (unpack(f, {arg}) < 0) goto error;", onward, None
        if op == "GET_AITER":
            return "value = pop(f); result = PyObject_GetAIter(value); Py_DECREF(value); PUSH(result);", onward, None
        if op == "GET_ANEXT":
            return "PUSH(async_next(peek(f, 1)));", onward, None
        if op == "END_ASYNC_FOR":
            return ("value = pop(f); if (!PyErr_GivenExceptionMatches(value, PyExc_StopAsyncIteration)) "
                    "{ PyErr_SetRaisedException(value); goto error; } Py_DECREF(value); drop(f, 1);", onward, None)
        if op == "CALL_INTRINSIC_1" and arg == 4 and fn.__code__.co_flags & inspect.CO_ASYNC_GENERATOR:
            # The async step distinguishes a yield from a delegated suspension.
            return "", onward, None
        if coroutine and op == "YIELD_VALUE" and following is not None:
            return (f"f->fault = fault; f->pc = {following}; f->delegating = 0; f->suspended = 1; return pop(f);",
                    (following,), None)
        if coroutine and op == "GET_YIELD_FROM_ITER":
            return "value = pop(f); result = PyObject_GetIter(value); Py_DECREF(value); PUSH(result);", onward, None
        if coroutine and op == "GET_AWAITABLE":
            return "PUSH(awaitable(pop(f)));", onward, None
        if coroutine and op == "SEND":
            return f"""
    value = pop(f);
    send_status = PyIter_Send(peek(f, 1), value, &result);
    Py_DECREF(value);
    if (send_status == PYGEN_ERROR) goto error;
    if (send_status == PYGEN_NEXT) {{
        f->fault = fault; f->delegating = 1;
        f->pc = {instruction.offset};
        f->await_done = {target};
        f->suspended = 1;
        return result;
    }}
    PUSH(result);
    goto at_{target};""", (), target
        if coroutine and op == "END_SEND":
            return "value = pop(f); drop(f, 1); PUSH(value);", onward, None
        if op in {"RETURN_VALUE", "RETURN_CONST"}:
            if op == "RETURN_CONST":
                prepare = self.load_constant(_ref(instruction, ReferenceKind.CONSTANT))
            else:
                prepare = ""
            result = "f->returning = 1; return finish_coroutine(pop(f));" if coroutine else "return pop(f);"
            return f"{prepare} {result}", (), None
        raise UnsupportedNativeCode(f"{op} at bytecode offset {instruction.offset}")

    def emit_body(self, fn, symbol):
        node = self.discovered.get(id(fn.__code__))
        graph = node.code if node is not None else lower_code(fn.__code__)
        code = graph.source
        generator = 2 if code.co_flags & inspect.CO_ASYNC_GENERATOR else int(bool(code.co_flags & inspect.CO_GENERATOR))
        coroutine = generator or bool(code.co_flags & inspect.CO_COROUTINE)
        if code.co_flags & inspect.CO_ITERABLE_COROUTINE:
            self.diagnostics.add("signature", diagnostic_owner(fn), f"{code.co_qualname}: generator protocol required")
        named = code.co_argcount + code.co_kwonlyargcount
        names = ", ".join(str(self.runtime_slot(key)) for key in code.co_varnames[:named]) or "0"
        layout = (
            code.co_argcount, code.co_posonlyargcount, named,
            int(bool(code.co_flags & inspect.CO_VARARGS)), int(bool(code.co_flags & inspect.CO_VARKEYWORDS)),
            self.runtime_slot(fn.__defaults__), self.runtime_slot(fn.__kwdefaults__), self.runtime_slot(code.co_qualname),
        )
        signature = ", ".join(map(str, layout))
        facts = self.analysis.contextual(fn, graph, self.parameters.get(symbol))
        self.direct_loads = set(facts.call_loads.values())
        try:
            instructions = list(lower_units(
                graph, fn.__globals__, fn.__builtins__, self.writes.get(id(fn.__globals__), ()), facts.literals,
                self.writes, complete_namespace=id(fn.__globals__) in self.source_units,
            ))
        except ValueError as exc:
            raise UnsupportedNativeCode(str(exc)) from exc
        instructions = fuse(graph, instructions, self.diagnostics.analysis)
        if id(fn.__globals__) not in self.source_units:
            instructions = fold_identities(graph, instructions, fn.__globals__,
                                           self.writes.get(id(fn.__globals__), ()), self.diagnostics.analysis)
        variants = facts.variants
        self.diagnostics.analysis.update({
            "reachable_blocks": len(facts.blocks),
            "resolved_calls": len(facts.calls),
            "proven_branches": len(facts.branches),
        })
        slots = len(local_layout(code))
        cells = len(code.co_freevars)
        nested = isinstance(fn, NestedBody)
        environment = "self" if nested else "NULL"
        module = "PyTuple_GET_ITEM(self, 0)" if nested else "self"
        guard = 'if (!PyTuple_CheckExact(self)) { PyErr_SetString(PyExc_TypeError, "unbound nested body"); return NULL; }' if nested else ""
        class_body = nested and not code.co_flags & inspect.CO_OPTIMIZED
        if class_body:
            guard += ' if (count != 1 || keys) { PyErr_SetString(PyExc_TypeError, "expected class namespace"); return NULL; } count = 0;'
        init_namespace = "f->namespace = Py_NewRef(args[0]);" if class_body else ""
        init_cells = ""
        if cells:
            source = "PyTuple_GET_ITEM(env, 3)" if nested else f"PyTuple_GET_ITEM(pool, {self.runtime_slot(fn.__closure__)})"
            init_cells = f"if (install_cells(f, {source}, {cells}) < 0) {{ Py_DECREF(f); return NULL; }}"

        by_offset = {ins.offset: ins for ins in instructions}
        regions = tuple(
            region for region in graph.handlers
            if not coroutine or by_offset[region.target].opcode not in {"CLEANUP_THROW", "CALL_INTRINSIC_1"}
        )
        if coroutine:
            start = 0
            while start < len(instructions) and instructions[start].opcode in {"MAKE_CELL", "COPY_FREE_VARS", "EXTENDED_ARG"}:
                start += 1
            if [ins.opcode for ins in instructions[start:start + 2]] != ["RETURN_GENERATOR", "POP_TOP"]:
                raise UnsupportedNativeCode("unsupported coroutine prologue")
            del instructions[start:start + 2]
        offsets = [ins.offset for ins in instructions]
        next_offset = dict(zip(offsets, offsets[1:]))
        block_successors = {block.instructions[-1].offset: block.successors for block in graph.blocks}
        pending = deque([offsets[0]])
        emitted = {}
        captured = {}
        sends = []
        handler_edges = {}
        while pending:
            offset = pending.popleft()
            if offset in emitted:
                continue
            ins = by_offset[offset]
            self.demand.origin = (symbol, offset)
            self.module_site = set()
            try:
                if offset in variants and ins.opcode == "LOAD_GLOBAL":
                    target, arguments = variants[offset]
                    slot = self.variant_slot(target, arguments)
                    body = f'PUSH(PyObject_GetAttrString(f->module, "body_{slot}")); STACK[f->sp++] = NULL;'
                    successors, jump = (next_offset[offset],), None
                elif offset in facts.branches:
                    jump = ins.target if facts.branches[offset] else next_offset[offset]
                    body, successors = f"drop(f, 1); goto at_{jump};", ()
                else:
                    body, successors, jump = self.emit_instruction(fn, ins, next_offset.get(offset), coroutine)
            except UnsupportedNativeCode as exc:
                self.diagnostics.add(
                    "lowering", diagnostic_owner(fn), f"{body_name(fn)}: {exc}",
                    offset=offset, opcode=ins.opcode,
                )
                body, jump = "", None
                successors = block_successors.get(offset, (next_offset.get(offset),))
            finally:
                if self.module_site:
                    captured[offset] = self.module_site
                self.module_site = None
            emitted[offset] = body
            pending.extend(next_ for next_ in (*successors, jump) if next_ is not None)
            region = next((region for region in regions if region.start <= offset < region.end), None)
            if region is not None:
                handler_edges[offset] = region
                pending.append(region.target)
            if ins.opcode == "YIELD_VALUE" and offset in next_offset:
                sends.append(next_offset[offset])
            if ins.opcode == "SEND":
                sends.extend((offset, ins.target))
        if self.flow and id(fn) in self.flow_sources:
            self.demand.live[symbol] = set(emitted)
        if self.targets:
            self.targets.inspect_body(fn, symbol, instructions, emitted, graph)
        self.namespaces.observe(fn, instructions, set(emitted), facts.literals, captured)
        labels = "\n".join(f"at_{offset}: fault = {offset}; {emitted[offset]}" for offset in sorted(emitted))
        handler_cases = "\n".join(
            f"case {offset}: if (unwind(f, {region.stack_depth}, {int(region.push_last_instruction)}, fault) < 0) return NULL;"
            f" goto at_{region.target};"
            for offset, region in sorted(handler_edges.items())
        )
        continuation = ""
        if coroutine:
            cases = " ".join(f"case {offset}: goto at_{offset};" for offset in dict.fromkeys(sends))
            continuation = f"""
    if (f->suspended) {{
        f->suspended = 0;
        if (!sent) {{ fault = f->fault; goto error; }}
        PUSH(Py_NewRef(sent));
        switch (f->pc) {{ {cases} }}
        PyErr_SetString(PyExc_SystemError, "invalid native coroutine continuation");
        goto error;
    }}"""
        wrapper = "return (PyObject *)f;" if coroutine else f"""
    PyObject *result = resume_{symbol}((PyObject *)f, Py_None);
    Py_DECREF(f);
    return result;"""
        return f"""
static PyObject *resume_{symbol}(PyObject *frame, PyObject *sent) {{
    Frame *f = (Frame *)frame;
    PyObject *pool = ((State *)PyModule_GetState(f->module))->constants;
    PyObject *value, *result;
    int condition;
    unsigned fault = 0;
    PySendResult send_status;
    {continuation}
    goto at_{offsets[0]};
{labels}
    PyErr_SetString(PyExc_SystemError, "native body fell through");
error:
    switch (fault) {{ {handler_cases} }}
    return NULL;
}}
static PyObject *body_{symbol}(PyObject *self, PyObject *const *args, Py_ssize_t count, PyObject *keys) {{
    {guard}
    PyObject *module = {module}, *env = {environment};
    static const Py_ssize_t names[] = {{{names}}};
    static const Signature signature = {{{signature}, names}};
    PyObject *pool = ((State *)PyModule_GetState(module))->constants;
    /*RELOCATION_GUARD*/
    Frame *f = make_frame(module, pool, env, {int(generator)}, &signature, args, count, keys, {slots},
                          {code.co_stacksize}, resume_{symbol});
    if (!f) return NULL;
    {init_namespace}
    {init_cells}
    {wrapper}
}}
"""

    def emit(self):
        self.flow_sources = {e[0] for e in self.flow.edges} if self.flow else set()
        definitions = {}
        startup = []
        constructors = {}
        registrations = []
        populated = 0
        registered = 0
        while (
            self.demand.ready or self.demand.pending
            or populated < len(self.startup.pending)
            or registered < len(self.startup.virtual_registrations)
            or len(constructors) < len(self.startup.constructors)
            or self.owner_fields
        ):
            while self.owner_fields:
                _, (namespace, key, value) = self.owner_fields.popitem()
                self.demand.origin = (None, None)
                self.namespace_slot(namespace, [(key, value)])
            while self.demand.ready:
                symbol = self.demand.ready.popleft()
                fn = self.functions[symbol]
                self.demand.origin = (symbol, None)
                self.diagnostics.active_symbol = symbol
                self.diagnostics.functions_checked += 1
                while len(self.body_slots) <= symbol:
                    self.body_slots.append(set())
                try:
                    definitions[symbol] = self.emit_body(fn, symbol)
                except UnsupportedNativeCode as exc:
                    self.diagnostics.add("lowering", diagnostic_owner(fn), f"{body_name(fn)}: {exc}")
                    definitions[symbol] = ""
                finally:
                    self.diagnostics.active_symbol = None
            while populated < len(self.startup.pending) and len(constructors) == len(self.startup.constructors):
                value, slot = self.startup.pending[populated]
                self.demand.origin = self.demand.pool[slot]
                self.diagnostics.startup_objects_checked += 1
                try:
                    slot_for = self.namespaces.cell_slot if type(value) is CellType else self.constant_slot
                    rows = self.startup.fill(value, slot, slot_for)
                    if isinstance(value, type):
                        startup.extend((slot, row) for row in rows)
                    elif rows:
                        startup.append((slot, "\n    ".join(rows)))
                except (UnsupportedNativeCode, StartupBindingError) as exc:
                    owner = value.__qualname__ if isinstance(value, type) else type(value).__qualname__
                    self.diagnostics.add("startup", value, f"startup binding for {owner}: {exc}")
                populated += 1
            while registered < len(self.startup.virtual_registrations):
                owner, child = self.startup.virtual_registrations[registered]
                self.demand.origin = self.demand.pool[owner]
                target = self.runtime_slot(child)
                registrations.append(
                    f'    value = PyObject_CallMethod(PyTuple_GET_ITEM(pool, {owner}), "register", "O", '
                    f"PyTuple_GET_ITEM(pool, {target})); if (!value) goto failed; Py_DECREF(value);"
                )
                registered += 1
            while len(constructors) < len(self.startup.constructors):
                slot, cls, args = self.startup.constructors[len(constructors)]
                self.demand.origin = self.demand.pool[slot]
                constructor = pool_reference(self.constant_slot(cls))
                arguments = pool_reference(self.constant_slot(args))
                containers = self.constructor_containers(args)
                constructors[slot] = (f"construct_linked_instance({constructor}, {arguments})", containers)
            self.namespaces.flush()
            if self.flow:
                self.demand.propagate(self.flow, self.symbols)
            self.demand.close_frontier()
        if self.flow:
            self.demand.report_flow(self.flow, self.diagnostics, body_name)
            self.targets.finish(self.diagnostics, self.demand, self.symbols, self.functions, body_name)
        definitions = [definitions[i] for i in range(len(self.functions))]
        self.demand.explain(self.diagnostics, [body_name(fn) for fn in self.functions])
        self.diagnostics.analysis.update(self.analysis.metrics)
        self.diagnostics.analysis["module_slots"] = len(self.namespaces.modules)
        self.diagnostics.analysis["module_fields"] = sum(map(len, self.namespaces.reads.values()))
        self.diagnostics.analysis["module_escapes"] = len(self.namespaces.escapes)
        for _, slot, exports in self.imports.values():
            for name, target in exports.items():
                startup.append((slot, f"if (PyModule_AddObjectRef({pool_reference(slot)}, "
                                f"{_c_bytes(name.encode())}, {pool_reference(target)}) < 0) goto failed;"))
        self.diagnostics.resource_snapshots = [
            {"node": self.diagnostics.nodes.get(identity), "bytes": size}
            for identity, size in self.startup.snapshot_sizes.items()
        ]
        self.diagnostics.analysis.update({
            "resource_weak_relocations": self.startup.resource_weakrefs,
            "resource_weak_targets": len(self.startup.resource_slots),
        })
        # Check the relocation graph independently of failed body lowering.
        # Pending capture passes and incomplete bindings cannot be ordered yet.
        if ((self.diagnostics.import_roots and self.diagnostics.blockers) or
                any(row["stage"] != "lowering" for row in self.diagnostics.blockers.values())):
            raise NativePreflightError(self.diagnostics.report())
        methods = "\n".join(
            f'    {{"body_{slot}", (PyCFunction)(void(*)(void))body_{slot}, METH_FASTCALL | METH_KEYWORDS, NULL}},'
            for slot in range(len(self.functions))
        )
        virtual = "\n".join(registrations)
        caches = "\n".join(self.startup.cache_restores)
        activate = "\n".join(self.startup.activations)
        late = set()
        try:
            initializations = order_startup(
                self.constants, startup, constructors, resources=self.startup.resource_owners,
                activate=virtual + "\n" + activate, late=late,
            )
        except ValueError as exc:
            self.diagnostics.add("startup", self.functions[0], exc)
            raise NativePreflightError(self.diagnostics.report()) from exc
        self.diagnostics.analysis["ordered_startup_slots"] = len(self.constants)
        if self.diagnostics.blockers:
            raise NativePreflightError(self.diagnostics.report())
        if late:
            virtual = activate = ""
            for i, slots in enumerate(self.body_slots):
                missing = " || ".join(f"!PyTuple_GET_ITEM(pool, {s})" for s in sorted(late & slots))
                if missing:
                    guard = ('if (' + missing + ') { PyErr_SetString(PyExc_RuntimeError, '
                             '"startup accessed a pending weak binding"); return NULL; }')
                    definitions[i] = definitions[i].replace("/*RELOCATION_GUARD*/", guard)
        release = "\n".join(
            f"    value = PyTuple_GET_ITEM(pool, {slot}); PyTuple_SET_ITEM(pool, {slot}, Py_NewRef(Py_None)); Py_DECREF(value);"
            for slot in range(len(self.constants)) if slot not in self.runtime_slots
        )
        resources = ""
        if self.resources.members:
            materialize = []
            for name, value in self.resources.members.items():
                data, stored = ("NULL", b"") if value is None else self.payloads.add(value)
                length = 0 if value is None else len(value)
                materialize.append(
                    f"    if (materialize_resource(resource_root, {_c_bytes(name.encode())}, {data}, {len(stored)}, {length}) < 0) goto failed;"
                )
            resources = """
    state->resource_dir = construct_host_type("tempfile", "TemporaryDirectory");
    if (!state->resource_dir) goto failed;
    resource_root = PyObject_GetAttrString(state->resource_dir, "name");
    if (!resource_root) goto failed;
    state->resource_root = resource_root;
""" + "\n".join(materialize)
        bind_entry = ""
        if self.receiver is not None:
            bind_entry = f"""
    PyObject *bound = PyMethod_New(entry, PyTuple_GET_ITEM(pool, {self.receiver}));
    Py_DECREF(entry);
    return bound;"""
        else:
            bind_entry = "return entry;"
        extension_loader = ""
        if self.extensions:
            self.diagnostics.analysis["deferred_extensions"] = len(self.extensions)
            expose = "\n".join(
                f"    if ((state->imports[{index}].ready || state->imports[{index}].thread == thread) && "
                f"PyDict_SetItemString(names, {_c_bytes(name.encode())}, "
                f"PyTuple_GET_ITEM(state->constants, {slot})) < 0) goto done;"
                for name, (slot, _, index, _) in self.deferred.items()
            )
            extension_loader = f"""
static PyObject *load_extension(Frame *f, const char *name) {{
    State *state = PyModule_GetState(f->module);
    unsigned long thread = PyThread_get_thread_ident();
    PyObject *names = PyDict_New(), *result = NULL;
    if (!names) return NULL;
{expose}
    result = PyObject_CallMethod(f->module, "_load_extension", "sO", name, names);
done:
    Py_DECREF(names);
    return result;
}}
"""
        return self.payloads.declarations(_c_bytes) + f"\n#define IMPORT_COUNT {max(1, len(self.deferred))}\n" + """
static PyMethodDef methods[];
typedef struct { PyObject *constants, *resource_dir, *resource_root; UnitState imports[IMPORT_COUNT]; } State;
#define PUSH(value) do { if (push(f, (value)) < 0) goto error; } while (0)
#define STACK (f->values + f->locals)
""" + extension_loader + "".join(definitions) + f"""
static PyObject *create_app(PyObject *module, PyObject *ignored) {{
    PyObject *entry = PyObject_GetAttrString(module, "body_0");
    if (!entry) return NULL;
    PyObject *pool = ((State *)PyModule_GetState(module))->constants;
    {bind_entry}
}}
static PyMethodDef methods[] = {{
    {{"create_app", create_app, METH_NOARGS, NULL}},
{methods}
    {{NULL}}
}};
static int visit_module(PyObject *module, visitproc visit, void *arg) {{
    State *state = (State *)PyModule_GetState(module);
    Py_VISIT(state->constants);
    Py_VISIT(state->resource_dir);
    Py_VISIT(state->resource_root);
    return 0;
}}
static int clear_module(PyObject *module) {{
    State *state = (State *)PyModule_GetState(module);
    Py_CLEAR(state->constants);
    Py_CLEAR(state->resource_root);
    Py_CLEAR(state->resource_dir);
    return 0;
}}
static struct PyModuleDef definition = {{
    PyModuleDef_HEAD_INIT, "_tgpkhot_program", NULL, sizeof(State), methods,
    NULL, visit_module, clear_module, NULL
}};
PyMODINIT_FUNC PyInit__tgpkhot_program(void) {{
    if (PyType_Ready(&agen_type) < 0 || PyType_Ready(&step_type) < 0) return NULL;
    if (PyType_Ready(&linked_function_type) < 0 || PyType_Ready(&frame_type) < 0 || PyType_Ready(&generator_type) < 0) return NULL;
    PyObject *module = PyModule_Create(&definition);
    if (!module) return NULL;
    PyObject *pool = PyTuple_New({len(self.constants)}), *value, *resource_root = NULL;
    State *state = (State *)PyModule_GetState(module);
    int status;
    if (!pool) goto failed;
    state->constants = pool;
{resources}
{initializations}
{caches}
    if (PyModule_AddIntConstant(module, "ABI_VERSION", 1) < 0) goto failed;
{virtual}
{activate}
{release}
    return module;
failed:
    Py_DECREF(module);
    return NULL;
}}
"""


class CBackend:
    """Adapter for the existing C backend during compiler migration."""

    def __init__(self, resources, dependencies, diagnostics):
        self.resources = resources
        self.dependencies = dependencies
        self.diagnostics = diagnostics

    def emit(self, program):
        graph = program.graph
        entry = graph.nodes[graph.roots["entry"]].value
        return emit_app_c(
            entry, graph=graph, resources=self.resources, dependencies=self.dependencies,
            diagnostics=self.diagnostics,
            reachability=program.reachability,
        )


def emit_app_c(entry: FunctionType | MethodType, *, graph=None, resources=None, dependencies=None, diagnostics=None, reachability=None) -> str:
    if sys.version_info[:2] != (3, 13):
        raise ValueError("Native operation emission requires CPython 3.13")
    bound = type(entry) is MethodType
    function = entry.__func__ if bound else entry
    if type(function) is not FunctionType or function.__code__.co_argcount != 3 + bound:
        raise UnsupportedNativeCode("ASGI entry must accept scope, receive, and send")
    try:
        return _Emitter(entry, graph, resources, dependencies, diagnostics, reachability).emit()
    except NativePreflightError:
        raise
    except UnsupportedNativeCode as exc:
        if bound:
            raise UnsupportedNativeCode(f"{function.__qualname__} or its receiver: {exc}") from exc
        raise
