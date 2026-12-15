"""Canonical module identity and use-driven namespace linking for native emission."""

import builtins
from collections import defaultdict, deque
import dis
from importlib.machinery import ModuleSpec, SourceFileLoader
import sys
from types import CodeType, FunctionType, GetSetDescriptorType, ModuleType

from .values import Names
from .native_deps import extension_module


def receiver_keys(fn, graph, live, writes):
    """Bound __getattr__ keys only for private, nonescaping hook receivers."""
    if (type(fn) is not FunctionType or fn.__name__ != "__getattr__" or graph is None
            or fn.__code__.co_argcount != 2 or fn.__code__.co_cellvars):
        return None
    receiver, key = fn.__code__.co_varnames[:2]
    ops = list(dis.get_instructions(fn))
    for i, ins in enumerate(ops):
        if ins.opname.startswith(("STORE_FAST", "DELETE_FAST")):
            if key in (ins.argval if isinstance(ins.argval, tuple) else (ins.argval,)):
                return None
        if "FAST" in ins.opname and receiver in (
                ins.argval if isinstance(ins.argval, tuple) else (ins.argval,)):
            # The hook can cache its result in self.__dict__[key]. Passing
            # self or the dictionary anywhere else makes the key set open.
            tail = ops[i + 1:i + 4]
            receiver_load = ins.opname == "LOAD_FAST" or (
                ins.opname == "LOAD_FAST_LOAD_FAST" and ins.argval[-1] == receiver
                and ins.argval[0] != receiver)
            if (not receiver_load or [x.opname for x in tail] !=
                    ["LOAD_ATTR", "LOAD_FAST", "STORE_SUBSCR"]
                    or tail[0].argval != "__dict__" or tail[1].argval != key):
                return None
    roots = set(graph.roots.values())
    nodes = graph.nodes
    hook = live.index_of(fn)
    if hook is None or hook in roots:
        return None

    def incoming(indices):
        for owner in live.strong:
            node = nodes[owner]
            for label, child in node.references:
                if child in indices and not label.startswith("observed:"):
                    yield owner, node, label

    classes = set()
    for index, node, label in incoming({hook}):
        if (node.kind != "class" or label != "__getattr__" or type(node.value) is not type
                or node.value.__bases__ != (object,) or index in roots):
            return None
        classes.add(index)
    if not classes:
        return None
    instances = set()
    for index, node, label in incoming(classes):
        if (type(node.value) is GetSetDescriptorType and label.endswith(":__objclass__")
                and node.value.__name__ in ("__dict__", "__weakref__")):
            continue
        if node.kind != "instance" or label != "class" or index in roots:
            return None
        instances.add(index)
    if not instances:
        return None
    names = set()
    for _, node, label in incoming(instances):
        if node.kind != "function" or not label.startswith("global:"):
            return None
        alias = label[7:]
        if alias in writes.get(id(node.value.__globals__), ()):
            return None
        pending = [node.value.__code__]
        for code in pending:
            pending.extend(c for c in code.co_consts if type(c) is CodeType)
            if {"globals", "eval", "exec"}.intersection(code.co_names):
                return None
            ops = list(dis.get_instructions(code))
            for i, op in enumerate(ops):
                if op.opname not in ("LOAD_GLOBAL", "LOAD_NAME") or op.argval != alias:
                    continue
                if i + 1 == len(ops) or ops[i + 1].opname != "LOAD_ATTR":
                    return None
                field = ops[i + 1].argval
                if field.startswith("__"):
                    return None
                names.add(field)
    return Names(frozenset(names)) if names else None


def private_module(value):
    if type(value) is not ModuleType or extension_module(value):
        return False
    name = vars(value).get("__name__")
    return not (type(name) is str and name.partition(".")[0] in sys.stdlib_module_names
                and sys.modules.get(name) is value)


class NamespaceLinker:
    """Allocate identities before filling fields. Follow aliases to a fixed point."""

    def __init__(self, emitter):
        self.emitter = emitter
        self.slots = {}
        self.modules = {}
        self.observed = set()
        self.escapes = {}
        self.reads = defaultdict(set)
        self.pending = deque()
        self.seen = set()
        self.globals = defaultdict(set)
        self.users = defaultdict(list)
        self.complete = set()
        self.receiver_domains = {}

    def slot(self, namespace, fields=()):
        identity = id(namespace)
        if identity not in self.slots:
            # The token retains a pool identity even for anonymous function globals.
            token = object()
            slot = self.emitter.allocate_namespace(token, namespace.get("__name__"))
            self.slots[identity] = (token, slot, {})
        _, slot, exports = self.slots[identity]
        for key, value in fields:
            private = private_module(value)
            if self.emitter.module_site is not None and private:
                self.emitter.module_site.add(value)
            if key not in exports:
                exports[key] = self.bind(value) if private else self.emitter.constant_slot(value)
        return slot

    def cell_slot(self, value):
        # LOAD_DEREF consumers were recorded when emitting the owning bodies.
        return self.bind(value) if private_module(value) else self.emitter.constant_slot(value)

    def bind(self, module):
        key = id(module)
        self.modules[key] = module
        slot = self.slot(vars(module))
        self.emitter.constant_slots[key] = slot
        return slot

    def escape(self, module, reason):
        self.escapes.setdefault(module, reason)

    def read(self, module, key):
        if key == "__dict__":
            self.escape(module, "module dictionary observed")
            return
        fields = vars(module)
        if key not in fields and "__getattr__" in fields:
            key = "__getattr__"
        if key in fields and key not in self.reads[module]:
            self.reads[module].add(key)
            self.pending.append((module, key))

    def observe(self, fn, instructions, live, literals, captured):
        """Index uses once per emitted body. Unobserved branches add no demands."""
        namespace = fn.__globals__
        identity = id(namespace)
        source = identity in self.emitter.source_units
        aliases = {}
        if getattr(fn, "__closure__", None):
            for name, cell in zip(fn.__code__.co_freevars, fn.__closure__):
                try:
                    value = cell.cell_contents
                except ValueError:
                    continue
                if private_module(value):
                    aliases[name] = value
        if not (captured or aliases or source):
            return
        body = (fn, instructions, live, literals)
        for i, ins in enumerate(instructions):
            if ins.offset not in live:
                continue
            op = ins.opcode
            if op in ("LOAD_NAME", "LOAD_GLOBAL") and source:
                key = (identity, ins.references[0].value)
                self.users[key].append((body, i))
                for module in self.globals[key]:
                    self.follow(module, body, i)
            if op == "LOAD_DEREF" and ins.references[0].value in aliases:
                self.follow(aliases[ins.references[0].value], body, i)
            for module in captured.get(ins.offset, ()):
                if op in ("IMPORT_CAPTURED", "LOAD_NAMESPACE", "IMPORT_CHILDREN"):
                    owner, fields, *_ = ins.references[-1].value
                    names = {k for k, v in fields if v is module}
                    found = False
                    for j in range(i + 1, len(instructions)):
                        item = instructions[j]
                        if item.opcode == "IMPORT_FROM" and item.references[0].value in names:
                            self.follow(module, body, j)
                            found = True
                        if item.opcode not in ("IMPORT_FROM", "IMPORT_LAZY_MEMBER", "STORE_FAST", "STORE_NAME", "STORE_DEREF"):
                            break
                    if not found:
                        self.escape(module, "unbounded module re-export")
                elif op in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_LINKED_ATTRIBUTE", "IMPORT_OBJECT",
                            "IMPORT_DOTTED", "IMPORT_TREE"):
                    self.follow(module, body, i)
                else:
                    self.escape(module, op)

    def follow(self, module, body, index):
        fn, ops, live, literals = body
        self.observed.add(module)
        work = [index]
        visited = set()
        while work:
            i = work.pop()
            if i in visited:
                continue
            visited.add(i)
            if i + 1 >= len(ops) or ops[i + 1].offset not in live:
                self.escape(module, "unresolved stack consumer")
                continue
            use = ops[i + 1]
            kind = use.opcode
            if kind in ("LOAD_ATTR", "STORE_ATTR", "DELETE_ATTR"):
                key = use.references[0].value
                if kind != "LOAD_ATTR":
                    self.emitter.diagnostics.module_writes.add((id(vars(module)), key))
                self.read(module, key)
                child = vars(module).get(key)
                if kind == "LOAD_ATTR" and private_module(child):
                    self.follow_child(child, body, i + 1)
            elif kind in ("IS_OP", "POP_TOP", "POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE") or (
                    kind in ("LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_CONST", "LOAD_GLOBAL")
                    and use.stack_delta == 1 and i + 2 < len(ops) and ops[i + 2].opcode == "IS_OP"):
                continue
            elif kind == "STORE_DEREF":
                self.cell_reads(module, fn.__code__, use.references[0].value)
            elif kind == "STORE_NAME" and fn.__code__.co_name == "<module>":
                key = (id(fn.__globals__), use.references[0].value)
                if module not in self.globals[key]:
                    self.globals[key].add(module)
                    for consumer, pos in self.users[key]:
                        self.follow(module, consumer, pos)
            elif kind in ("STORE_FAST", "STORE_FAST_LOAD_FAST"):
                name = use.references[0].value
                if {"locals", "vars", "eval", "exec"}.intersection(fn.__code__.co_names):
                    self.escape(module, "reflective local scope")
                for j, item in enumerate(ops):
                    if item.offset not in live or "FAST" not in item.opcode:
                        continue
                    refs = [ref.value for ref in item.references]
                    if name not in refs:
                        continue
                    if item.opcode in ("LOAD_FAST", "LOAD_FAST_CHECK"):
                        work.append(j)
                    elif item.opcode in ("LOAD_FAST_LOAD_FAST", "STORE_FAST_LOAD_FAST"):
                        if item.opcode == "LOAD_FAST_LOAD_FAST" and refs[0] == name:
                            self.escape(module, "paired argument")
                        if refs[-1] == name:
                            work.append(j)
                    elif item.opcode not in ("STORE_FAST", "STORE_FAST_STORE_FAST", "DELETE_FAST"):
                        self.escape(module, item.opcode)
            elif kind in ("LOAD_CONST", "LOAD_FAST", "LOAD_FAST_CHECK") and i:
                caller = ops[i - 1]
                name = caller.references[0].value if caller.opcode == "LOAD_GLOBAL" else None
                key = use.references[0].value if kind == "LOAD_CONST" else literals.get(use.offset)
                if (key is None and kind in ("LOAD_FAST", "LOAD_FAST_CHECK") and use.operand == 1
                        and fn.__code__.co_name == "__getattr__"):
                    if fn not in self.receiver_domains:
                        self.receiver_domains[fn] = receiver_keys(
                            fn, self.emitter.graph, self.emitter.reachability, self.emitter.writes)
                    key = self.receiver_domains[fn]
                keys = key.values if type(key) is Names else (key,)
                simple_call = (i + 2 < len(ops) and ops[i + 2].opcode == "CALL"
                               and ops[i + 2].operand == 2)
                with_default = (name == "getattr" and i + 3 < len(ops)
                                and ops[i + 2].opcode in {"LOAD_CONST", "LOAD_FAST", "LOAD_FAST_CHECK", "BIND_FUNCTION"}
                                and ops[i + 2].stack_delta == 1
                                and ops[i + 3].opcode == "CALL" and ops[i + 3].operand == 3)
                if (name in {"hasattr", "getattr"} and caller.operand & 1
                        and name not in fn.__globals__ and name not in self.emitter.writes.get(id(fn.__globals__), ())
                        and fn.__builtins__.get(name) is vars(builtins)[name]
                        and all(type(k) is str for k in keys)
                        and (simple_call or with_default)):
                    for k in keys:
                        self.read(module, k)
                        child = vars(module).get(k)
                        if name == "getattr" and private_module(child):
                            self.follow_child(child, body, i + (3 if with_default else 2))
                else:
                    self.escape(module, "unproven argument use")
            else:
                self.escape(module, kind)

    def cell_reads(self, module, code, name):
        """A cell created in this body can be read by nested code objects."""
        if name not in code.co_cellvars:
            self.escape(module, "externally shared cell")
            return
        pending = [code]
        for owner in pending:
            pending.extend(c for c in owner.co_consts if type(c) is CodeType and name in c.co_freevars)
            if {"locals", "vars", "eval", "exec"}.intersection(owner.co_names):
                self.escape(module, "reflective cell access")
                return
            ops = list(dis.get_instructions(owner))
            for j, item in enumerate(ops):
                if item.opname not in ("LOAD_DEREF", "LOAD_FROM_DICT_OR_DEREF") or item.argval != name:
                    continue
                if j + 1 == len(ops) or ops[j + 1].opname != "LOAD_ATTR" or ops[j + 1].is_jump_target:
                    self.escape(module, "unbounded cell consumer")
                    return
                key = ops[j + 1].argval
                self.read(module, key)
                child = vars(module).get(key)
                if private_module(child):
                    self.escape(child, "cell attribute")

    def follow_child(self, child, body, i):
        key = (id(child), id(body[0]), i)
        if key not in self.seen:
            self.seen.add(key)
            self.follow(child, body, i)

    def flush(self):
        """Resolve fields after all currently reachable aliases have been visited."""
        while True:
            size = len(self.modules), len(self.escapes)
            self._fill()
            if size == (len(self.modules), len(self.escapes)):
                break

    def _fill(self):
        for module in tuple(self.modules.values()):
            if module not in self.observed:
                self.escape(module, "untracked object alias")
            if module not in self.escapes or module in self.complete:
                continue
            self.complete.add(module)
            fields = vars(module)
            loader = fields.get("__loader__")
            spec = fields.get("__spec__")
            if (any(type(k) is not str or "\x00" in k for k in fields)
                    or loader is not None and type(loader) is not SourceFileLoader
                    or spec is not None and type(spec) is not ModuleSpec
                    or fields.get("__builtins__", vars(builtins)) is not vars(builtins)):
                self.emitter.diagnostics.add("binding", module,
                    f"builtins.module: module {module.__name__!r} requires a complete namespace ({self.escapes[module]})")
                continue
            for key in fields:
                self.read(module, key)
                self.emitter.diagnostics.module_writes.add((id(fields), key))
                if private_module(fields[key]):
                    self.escape(fields[key], "visible from complete namespace")
        while self.pending:
            module, key = self.pending.popleft()
            value = vars(module)[key]
            if (value is not vars(builtins) and id(value) not in self.emitter.discovered
                    and self.emitter.graph is not None):
                slot = self.slots[id(vars(module))][1] if id(vars(module)) in self.slots else len(self.modules)
                self.emitter.diagnostics.import_roots[f"namespace:{slot}:{module.__name__}:{key}"] = value
                continue
            slot = self.slots.get(id(vars(module)))
            self.emitter.demand.origin = self.emitter.demand.pool[slot[1]] if slot else (None, None)
            self.slot(vars(module), [(key, value)])
