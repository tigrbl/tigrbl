"""Positive call witnesses over the lifted CFG. An absent witness never proves dead code."""

import builtins
from collections import defaultdict, deque
from dataclasses import dataclass
import inspect
from types import FunctionType, MethodType

from .heap import ObjectHeap


@dataclass(frozen=True, slots=True)
class Bound:
    function: int
    receiver: int


@dataclass(frozen=True, slots=True)
class MappingGet:
    owner: int


EMPTY = frozenset()
NULL = object()


def one(item):
    return frozenset((item,))


def merge_values(a, b, unknown=EMPTY):
    if a == b:
        return a
    if a is NULL or b is NULL:
        return unknown
    return a | b


class IdentityFlow:
    """Propagate captured identities and allocation sites, never invoking user code.

    Sets contain possible identities only. Unknown inputs can coexist with witnesses.
    Revisit callers on new returns and field readers on new writes, even across
    cycles. No specialization or pruning may assume a set is exhaustive.
    """

    def __init__(self, graph, host=()):
        self.nodes = {id(node.value): node for node in graph.nodes}
        self.host = host
        self.heap = ObjectHeap(self.nodes, graph.nodes)
        self.inputs = {}
        self.returns = defaultdict(frozenset)
        self.callers = defaultdict(set)
        self.edges = set()
        self.work = deque()
        self.queued = set()
        self.unresolved = set()
        self.visits = 0

    def enqueue(self, key):
        if key not in self.queued:
            self.queued.add(key)
            self.work.append(key)

    def activate(self, fn, receiver, args, keywords):
        if id(fn) not in self.nodes or id(fn) in self.host:
            return None
        code = fn.__code__
        if id(code) not in self.nodes:
            return None
        key = id(fn), receiver
        fresh = key not in self.inputs
        values = self.inputs.setdefault(key, {})
        positional = len(args) - len(keywords)
        named = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
        items = list(enumerate(args[:min(positional, code.co_argcount)]))
        items.extend((named.index(name), value) for name, value in zip(keywords, args[positional:])
                     if name in named and named.index(name) >= code.co_posonlyargcount)
        for index, value in items:
            old = values.get(index, EMPTY)
            if value and not value <= old:
                values[index] = old | value
                fresh = True
        if fresh:
            self.enqueue(key)
        return key

    def run(self, entry):
        receiver = None
        args = ()
        if type(entry) is MethodType:
            receiver = id(entry.__self__)
            entry = entry.__func__
            args = (one(receiver),)
        self.activate(entry, receiver, args, ())
        while self.work:
            key = self.work.popleft()
            self.queued.remove(key)
            self.visits += 1
            result = self.visit(key)
            if not result <= self.returns[key]:
                self.returns[key] |= result
                for caller in self.callers[key]:
                    self.enqueue(caller)
        return self

    def invoke(self, fn, receiver, args, keywords, reason):
        key = self.activate(fn, receiver, args, keywords)
        if key is None:
            self.unresolved.add((self.current[0], self.offset))
            return EMPTY
        self.edges.add((self.current[0], self.offset, id(fn), reason))
        self.callers[key].add(self.current)
        if fn.__code__.co_flags & (inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR):
            # The return value is only available after the suspension protocol.
            return EMPTY
        return self.returns[key]

    def read(self, objects, name):
        result = EMPTY
        for obj in objects:
            if type(obj) is not int:
                continue
            if name == "get" and type(self.heap.value(obj)) is dict:
                result |= one(MappingGet(obj))
                continue
            cls = self.heap.layout(obj)
            if cls is None:
                continue
            attr = self.heap.lookup(cls, name)
            if type(attr) is property:
                if type(attr.fget) is FunctionType:
                    result |= self.invoke(attr.fget, obj, (one(obj),), (), "property")
                continue
            result |= self.heap.read(obj, name, self.current)
            if type(attr) is FunctionType:
                result |= one(Bound(id(attr), obj))
            elif type(attr) is staticmethod:
                result |= self.heap.ref(attr.__func__)
        return result

    def call(self, targets, args, keywords):
        result = EMPTY
        if not targets:
            self.unresolved.add((self.current[0], self.offset))
        for target in targets:
            if type(target) is MappingGet:
                if len(args) in (1, 2) and not keywords:
                    result |= self.heap.items(one(target.owner), args[0], self.current)
                    if len(args) == 2:
                        result |= args[1]
                continue
            if type(target) is Bound:
                node = self.nodes.get(target.function)
                if node:
                    result |= self.invoke(node.value, target.receiver, (one(target.receiver), *args),
                                          keywords, "bound call")
                continue
            value = self.heap.value(target)
            if value is builtins.getattr and len(args) in (2, 3):
                for key in args[1]:
                    name = self.heap.value(key)
                    if type(name) is str:
                        result |= self.read(args[0], name)
                if len(args) == 3:
                    result |= args[2]
            elif type(value) is FunctionType:
                result |= self.invoke(value, None, args, keywords, "call")
            elif type(value) is MethodType:
                receiver = id(value.__self__)
                result |= self.invoke(value.__func__, receiver, (one(receiver), *args), keywords, "bound call")
            elif type(value) is type and self.heap.lookup(value, "__new__") is object.__new__:
                obj = self.heap.allocate(self.current[0], self.offset, value)
                init = self.heap.lookup(value, "__init__")
                if type(init) is FunctionType:
                    self.invoke(init, obj, (one(obj), *args), keywords, "constructor")
                result |= one(obj)
            else:
                cls = self.heap.layout(target)
                fn = self.heap.lookup(cls, "__call__") if cls is not None else None
                if type(fn) is FunctionType:
                    result |= self.invoke(fn, target, (one(target), *args), keywords, "callable object")
        return result

    # Proof passes share the CFG transfer functions. Missing values in an
    # exhaustive proof are top, whereas a missing witness contributes nothing.
    unknown = EMPTY

    def load_cell(self, cell):
        return self.heap.ref(cell.cell_contents)

    def load_global(self, fn, name):
        return self.heap.ref(fn.__globals__.get(name, fn.__builtins__.get(name)))

    def subscript(self, objects, keys):
        return self.heap.items(objects, keys, self.current)

    def visit(self, key, *, body=None):
        self.current = key
        unknown = self.unknown
        if body is None:
            fn = self.nodes[key[0]].value
            graph = self.nodes[id(fn.__code__)].code
        else:
            fn, graph = body
        if not graph or graph.python_version != (3, 13) or not graph.blocks:
            return EMPTY
        blocks = {b.instructions[0].offset: b for b in graph.blocks}
        start = next(iter(blocks))
        states = {start: (self.inputs[key].copy(), ())}
        queue = deque([start])
        result = EMPTY
        cells = dict(zip(fn.__code__.co_freevars, getattr(fn, "__closure__", None) or ()))
        positions = {name: i for i, name in enumerate(fn.__code__.co_varnames)}

        def schedule(target, values, stack):
            if target in states:
                old, before = states[target]
                values = {i: old.get(i, unknown) | values.get(i, unknown) for i in old.keys() | values.keys()}
                if len(before) != len(stack):
                    if unknown:
                        self.incomplete("incompatible stack at join")
                    stack = ()
                else:
                    stack = tuple(merge_values(a, b, unknown) for a, b in zip(before, stack))
                if (values, stack) == states[target]:
                    return
            states[target] = values.copy(), tuple(stack)
            queue.append(target)

        while queue:
            index = queue.popleft()
            block = blocks[index]
            local, stack = states[index]
            local, stack = local.copy(), list(stack)
            exceptional = local.copy()

            def pop():
                item = stack.pop() if stack else unknown
                return unknown if item is NULL else item

            for pos, ins in enumerate(block.instructions):
                self.offset = ins.offset
                op, arg = ins.opcode, ins.operand or 0
                name = ins.references[0].value if ins.references else None
                if unknown:
                    # A handler can observe the state before any raising instruction,
                    # including an assignment that is overwritten later in the block.
                    if block.exception_targets:
                        for slot in local.keys() | exceptional.keys():
                            exceptional[slot] = exceptional.get(slot, unknown) | local.get(slot, unknown)
                    self.observe(fn, ins, stack, local)
                if op in ("RESUME", "NOP", "EXTENDED_ARG", "COPY_FREE_VARS", "RETURN_GENERATOR"):
                    continue
                if op == "LOAD_CONST":
                    stack.append(self.heap.ref(name))
                elif op == "LOAD_GLOBAL":
                    stack.append(self.load_global(fn, name))
                    if arg & 1:
                        stack.append(NULL)
                elif op == "PUSH_NULL":
                    stack.append(NULL)
                elif op in ("LOAD_FAST", "LOAD_FAST_CHECK"):
                    stack.append(local.get(arg, unknown))
                elif op == "MAKE_CELL":
                    continue
                elif op == "LOAD_DEREF":
                    if name in cells:
                        try:
                            stack.append(self.load_cell(cells[name]))
                        except ValueError:
                            stack.append(unknown)
                    else:
                        stack.append(local.get(positions.get(name), unknown))
                elif op == "STORE_DEREF":
                    value = pop()
                    if name in positions:
                        local[positions[name]] = value
                elif op == "LOAD_FAST_LOAD_FAST":
                    stack.extend((local.get(arg >> 4, unknown), local.get(arg & 15, unknown)))
                elif op == "STORE_FAST":
                    local[arg] = pop()
                elif op == "STORE_FAST_STORE_FAST":
                    local[arg >> 4], local[arg & 15] = pop(), pop()
                elif op == "STORE_FAST_LOAD_FAST":
                    local[arg >> 4] = pop()
                    stack.append(local.get(arg & 15, unknown))
                elif op == "LOAD_ATTR":
                    stack.append(self.read(pop(), name))
                    if arg & 1:
                        stack.append(NULL)
                elif op == "BINARY_SUBSCR":
                    keys, objects = pop(), pop()
                    stack.append(self.subscript(objects, keys))
                elif op == "STORE_SUBSCR" and not unknown:
                    keys, objects, value = pop(), pop(), pop()
                    for obj in objects:
                        if type(obj) is int and type(self.heap.value(obj)) is dict:
                            for key_value in keys:
                                item = self.heap.value(key_value)
                                if type(item) in (str, int):
                                    for reader in self.heap.write(obj, ("item", item), value):
                                        self.enqueue(reader)
                elif op == "COPY" and 0 < arg <= len(stack):
                    stack.append(stack[-arg])
                elif op == "TO_BOOL":
                    pop()
                    stack.append(unknown)
                elif op == "STORE_ATTR" and not unknown:
                    objects, value = pop(), pop()
                    for obj in objects:
                        if type(obj) is int:
                            for reader in self.heap.write(obj, name, value):
                                self.enqueue(reader)
                elif op in ("CALL", "CALL_KW"):
                    keywords = ()
                    if op == "CALL_KW":
                        pop()
                        prev = block.instructions[pos - 1] if pos else None
                        if prev is None or prev.opcode != "LOAD_CONST":
                            stack.clear()
                            continue
                        keywords = prev.references[0].value
                    args = tuple(reversed([pop() for _ in range(arg)]))
                    marker = stack.pop() if stack else None
                    target = pop()
                    stack.append(self.call(target, args, keywords) if marker is NULL else unknown)
                elif op == "RETURN_VALUE":
                    result |= pop()
                elif op == "RETURN_CONST":
                    result |= self.heap.ref(name)
                elif op == "POP_TOP" or op.startswith("POP_JUMP"):
                    pop()
                elif op.startswith("JUMP"):
                    continue
                else:
                    if unknown and op in {"SEND", "FOR_ITER", "YIELD_VALUE", "END_SEND"}:
                        self.incomplete("resumption or iteration")
                    stack.clear()
                    if "FAST" in op:
                        local.clear()
            for target in block.successors:
                schedule(target, local, stack)
            for target in block.exception_targets:
                schedule(target, exceptional if unknown else local, ())
        return result
