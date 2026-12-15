"""Classify every live Python call, independently of positive receiver witnesses."""

from collections import Counter, defaultdict
from types import FunctionType, BuiltinFunctionType
import builtins

from .escape import OpenUse
from .interpreter import IdentityFlow, NULL
from .liveness import OPEN, UNKNOWN


class CallTargets(IdentityFlow):
    """Only finite, unconditionally bound Python function values can close a site.

    Unknown arguments, escaped values and unsupported operations produce top.
    Per-context witnesses never qualify as an exhaustive target set on their own.
    """

    unknown = UNKNOWN

    def __init__(self, flow, writes, liveness):
        # Share captured nodes without sharing computed heap updates.
        self.nodes = flow.nodes
        self.heap = flow.heap
        self.writes = writes
        self.inputs = {}
        self.closed = {}
        self.reasons = Counter()
        self.alternatives = {}
        self.liveness = liveness

    def load_global(self, fn, name):
        if name in self.writes.get(id(fn.__globals__), ()):
            return UNKNOWN
        value = fn.__globals__.get(name, fn.__builtins__.get(name))
        if type(value) is FunctionType:
            return self.heap.ref(value)
        if type(value) is BuiltinFunctionType and value is vars(builtins).get(name):
            return self.heap.ref(value)
        return UNKNOWN

    def load_cell(self, cell):
        return UNKNOWN

    def read(self, objects, name):
        return UNKNOWN

    def subscript(self, objects, keys):
        return UNKNOWN

    def call(self, targets, args, keywords):
        self.values[self.offset].update(targets or UNKNOWN)
        return UNKNOWN

    def incomplete(self, reason):
        # visit discards the operand stack at an unsupported transition.
        # Subsequent loads can still prove targets independently of that prefix.
        # The registry pass instead rejects lost aliases at such boundaries.
        pass

    def observe(self, fn, ins, stack, local):
        self.budget -= 1
        if self.budget < 0:
            raise OpenUse("analysis budget")
        if ins.opcode in ("CALL", "CALL_KW"):
            count = (ins.operand or 0) + int(ins.opcode == "CALL_KW")
            if len(stack) < count + 2 or stack[-count - 1] is not NULL:
                self.values[ins.offset].add(OPEN)

    def inspect_body(self, fn, symbol, instructions, emitted, graph=None):
        calls = {op.offset: op.opcode for op in instructions
                 if op.offset in emitted and op.opcode in ("CALL", "CALL_KW", "CALL_FUNCTION_EX")}
        if not calls:
            return
        reason = "runtime value"
        self.values = defaultdict(set)
        if graph is not None or id(fn) in self.nodes:
            self.budget = 8192
            key = id(fn), None
            self.inputs = {key: {}}
            try:
                self.visit(key, body=(fn, graph) if graph is not None else None)
            except OpenUse as exc:
                reason = str(exc)
                self.values.clear()
        else:
            reason = "nested or generated body"
        for offset, op in calls.items():
            possible = self.values.get(offset, set())
            known = {v for v in possible if v in self.nodes
                     and type(self.nodes[v].value) in (FunctionType, BuiltinFunctionType)}
            exact = self.liveness.sites.get((id(fn), offset))
            if exact:
                self.closed[symbol, offset] = exact
            elif known and known == possible:
                self.closed[symbol, offset] = known
            else:
                if known:
                    self.alternatives[symbol, offset] = known
                self.reasons["variadic call" if op == "CALL_FUNCTION_EX" else reason] += 1

    def finish(self, diagnostics, demand, symbols, functions, name):
        multi = []
        for (owner, offset), targets in self.closed.items():
            for identity in targets:
                slot = symbols.get(self.nodes[identity].value)
                if slot is not None:
                    demand.edges[owner][slot, "finite call", offset] = None
            if len(targets) > 1:
                multi.append({"body": name(functions[owner]), "offset": offset,
                              "targets": sorted(name(self.nodes[i].value) for i in targets)})
        diagnostics.target_sets = {
            "closed": len(self.closed), "open": sum(self.reasons.values()),
            "open_reasons": dict(self.reasons), "multiple_targets": multi,
            "partial_sets": len(self.alternatives),
        }
