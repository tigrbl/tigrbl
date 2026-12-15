"""Prove finite selections before allocating callable slots for captured mappings."""

from collections import Counter, defaultdict
from types import FunctionType
import inspect

from .escape import EscapeIndex, OpenUse, REFLECTION
from .interpreter import IdentityFlow, MappingGet, NULL, one


OPEN = object()
UNKNOWN = one(OPEN)


class TargetProof(IdentityFlow):
    """Track an unknown alternative explicitly, including at control-flow joins.

    A proof visits each reader with unrestricted parameters. It can follow a
    mapping through a direct helper only under that call's argument bindings.
    No observation from IdentityFlow is used to narrow an unknown value.
    """

    unknown = UNKNOWN

    def __init__(self, graph, escapes):
        super().__init__(graph)
        self.escapes = escapes
        self.active = set()

    def prove(self, index):
        readers, self.cells = self.escapes.readers(index)
        self.registry = id(self.heap.state[index].value)
        self.used = set()
        self.targets = defaultdict(set)
        self.open_sites = set()
        self.budget = 8192
        self.memo = {}
        # Only reader bodies analyzed with completely unknown inputs can
        # publish context-independent sets. Helpers retain local proofs only.
        self.roots = {id(reader) for reader in readers}
        for fn in readers:
            self.evaluate(fn, {})
        if not self.used:
            raise OpenUse("no closed reads")
        return self.used, {k: v for k, v in self.targets.items() if k not in self.open_sites and k[0] in self.roots}

    def incomplete(self, reason):
        raise OpenUse(reason)

    def evaluate(self, fn, arguments):
        if (fn in self.active or len(self.active) >= 32 or id(fn) not in self.nodes
                or REFLECTION.intersection(fn.__code__.co_names)):
            raise OpenUse("unresolved callee")
        key = id(fn), tuple(sorted(arguments.items()))
        if key in self.memo:
            return self.memo[key]
        body = self.nodes[id(fn.__code__)].code
        if any(region.stack_depth for region in body.handlers):
            raise OpenUse("exception handler retains operand stack")
        self.active.add(fn)
        self.inputs[key] = arguments
        try:
            result = self.visit(key) or UNKNOWN
            self.memo[key] = result
            return result
        finally:
            self.active.remove(fn)
            self.inputs.pop(key)

    def load_global(self, fn, name):
        if name in self.escapes.writes.get(id(fn.__globals__), ()):
            return UNKNOWN
        value = fn.__globals__.get(name)
        if id(value) == self.registry or type(value) is FunctionType:
            return self.heap.ref(value)
        return UNKNOWN

    def load_cell(self, cell):
        if id(cell) in self.cells:
            return self.heap.ref(cell.cell_contents)
        return UNKNOWN

    def tracked(self, values):
        return values is not NULL and (self.registry in values or MappingGet(self.registry) in values)

    def observe(self, fn, ins, stack, local):
        self.budget -= 1
        if self.budget < 0:
            raise OpenUse("proof budget")
        op = ins.opcode
        if op in ("STORE_DEREF", "DELETE_DEREF", "LOAD_CLOSURE", "LOAD_FROM_DICT_OR_GLOBALS"):
            raise OpenUse("cell mutation or nested capture")
        if op in ("LOAD_GLOBAL", "LOAD_CONST", "LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_LOAD_FAST",
                  "LOAD_DEREF", "STORE_FAST", "STORE_FAST_LOAD_FAST", "STORE_FAST_STORE_FAST",
                  "COPY", "NOP", "RESUME", "EXTENDED_ARG", "PUSH_NULL", "COPY_FREE_VARS",
                  "BINARY_SUBSCR", "LOAD_ATTR", "JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"):
            return
        if op == "CALL_KW" and any(self.tracked(v) for v in stack):
            raise OpenUse("keyword consumer")
        if op in ("CALL", "CALL_KW"):
            count = (ins.operand or 0) + int(op == "CALL_KW")
            if len(stack) < count + 2 or stack[-count - 1] is not NULL:
                if any(self.tracked(v) for v in stack):
                    raise OpenUse("unresolved call layout")
            return
        if op.startswith("POP_JUMP") or op in ("TO_BOOL", "POP_TOP", "RETURN_VALUE"):
            if stack and self.tracked(stack[-1]):
                raise OpenUse("observable result or condition")
            return
        if any(self.tracked(v) for v in stack):
            raise OpenUse("unsupported use: " + op)
        if "FAST" in op and any(self.tracked(v) for v in local.values()):
            raise OpenUse("untracked local alias")

    def read(self, objects, name):
        if self.tracked(objects):
            if name != "get" or objects != one(self.registry):
                raise OpenUse("observable attribute")
            return one(MappingGet(self.registry))
        return UNKNOWN

    def subscript(self, objects, keys):
        if self.tracked(keys):
            raise OpenUse("escaped lookup key")
        if not self.tracked(objects):
            return UNKNOWN
        if objects != one(self.registry):
            raise OpenUse("ambiguous mapping")
        result = set()
        table = self.heap.value(self.registry)
        for key in keys:
            name = self.heap.value(key)
            if type(name) is not str:
                raise OpenUse("unbounded key")
            self.used.add(name)
            if name in table:
                result.add(id(table[name]))
            else:
                result.add(OPEN)
        return frozenset(result) or UNKNOWN

    def call(self, targets, args, keywords):
        if targets == one(MappingGet(self.registry)):
            if keywords or len(args) not in (1, 2) or any(self.tracked(arg) for arg in args):
                raise OpenUse("unresolved mapping.get")
            result = self.subscript(one(self.registry), args[0])
            if OPEN in result:
                return result | (args[1] if len(args) == 2 else UNKNOWN)
            return result
        if self.tracked(targets):
            raise OpenUse("mapping callable escapes")
        site = self.current[0], self.offset
        callees = [self.heap.value(x) for x in targets]
        passed = any(self.tracked(arg) for arg in args)
        if not callees or any(type(fn) is not FunctionType for fn in callees):
            self.open_sites.add(site)
            if passed:
                raise OpenUse("unknown argument consumer")
            return UNKNOWN
        self.targets[site].update(id(fn) for fn in callees)
        if not passed:
            return UNKNOWN
        result = frozenset()
        for fn in callees:
            code = fn.__code__
            if (keywords or len(args) != code.co_argcount or code.co_kwonlyargcount
                    or code.co_flags & (inspect.CO_VARARGS | inspect.CO_VARKEYWORDS | inspect.CO_GENERATOR
                                        | inspect.CO_ASYNC_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ITERABLE_COROUTINE) or any(type(c) is type(code) for c in code.co_consts)):
                raise OpenUse("open helper signature")
            caller, offset = self.current, self.offset
            try:
                result |= self.evaluate(fn, dict(enumerate(args)))
            finally:
                self.current, self.offset = caller, offset
        return result or UNKNOWN


class ExecutableLiveness:
    def __init__(self, graph):
        self.omitted = {}
        self.cuts = {}
        self.reasons = Counter()
        self.closed = {}
        self.sites = {}
        candidates = {
            i for i, node in enumerate(graph.nodes)
            if type(node.value) is dict and node.value
            and all(type(k) is str and type(v) is FunctionType for k, v in node.value.items())
        }
        if not candidates:
            return
        escapes = EscapeIndex(graph, candidates)
        proof = TargetProof(graph, escapes)
        for index in sorted(candidates):
            table = graph.nodes[index].value
            try:
                used, targets = proof.prove(index)
            except OpenUse as exc:
                self.reasons[str(exc)] += 1
                continue
            self.closed[index] = targets
            for site, values in targets.items():
                self.sites.setdefault(site, set()).update(values)
            dead = table.keys() - used
            if dead:
                self.omitted[id(table)] = dead
                self.cuts[index] = {f"{prefix}:{i}" for i, k in enumerate(table) if k in dead
                                    for prefix in ("key", "value")}

    def report(self):
        return {"closed_mappings": len(self.closed),
                "omitted_entries": sum(map(len, self.omitted.values())),
                "retained_reasons": dict(self.reasons),
                "closed_sites": sum(len(sites) for sites in self.closed.values())}
