"""Context-sensitive receiver use. Unknown consumers prevent projection."""

import builtins
import inspect
from collections import defaultdict, deque
from types import CodeType, FunctionType

from .analysis import analyze, bind_literals, context_key
from .values import UNKNOWN
from .heap import RECEIVER, Escape, direct, join_into, pack, subscript, tracked


_NULL = object()
_SCALARS = (type(None), bool, int, float, complex, bytes, str)
_REFLECT = {"locals", "vars", "exec", "eval", "globals", "super", "dir"}


def lookup(cls, name):
    return next((vars(base)[name] for base in cls.__mro__ if name in vars(base)), None)


class AliasFlow:
    """Follow a single identity through a worklist of (function, argument set) contexts."""

    def __init__(self, graph, ids, receiver, state, mutable):
        self.graph, self.ids = graph, ids
        self.receiver, self.state, self.mutable = receiver, state, mutable
        self.fields = set()
        self.methods = set()
        self.pending = deque()
        self.queued = set()
        self.arguments = {}
        self.escapes = []
        self.calls = set()
        self.callers = defaultdict(set)
        self.returned = {}
        self.heap_sites = set()
        self.cell_writes = set()
        self.records = {}
        self.current = None
        self.captures = defaultdict(dict)
        self.globals = defaultdict(dict)
        self.self_fields = {}
        self.offset = None

    def enqueue(self, fn, indices=(), *, method=False, arguments=None):
        if type(fn) is not FunctionType or id(fn.__code__) not in self.ids:
            raise Escape("unresolved callable")
        if method:
            self.methods.add(fn)
        aliases = frozenset((i, RECEIVER) if type(i) is int else i for i in indices)
        arguments = arguments or {}
        context = fn, aliases, context_key(fn, arguments)
        if len(self.queued) > 4096:
            raise Escape("unbounded call contexts")
        if context not in self.queued:
            self.queued.add(context)
            self.arguments[context] = arguments
            self.pending.append(context)
        return context

    def result(self, target, indices, *, method=False, arguments=None):
        callee = self.enqueue(target, indices, method=method, arguments=arguments)
        self.callers[callee].add(self.current)
        return self.returned.get(callee)

    def run(self):
        exposed = set(self.queued)
        failed = set()
        while self.pending:
            self.current = self.pending.popleft()
            if self.current in failed:
                continue
            fn, indices, _ = self.current
            self.offset = None
            try:
                self.visit(fn, indices)
            except Escape as exc:
                failed.add(self.current)
                self.escapes.append({"function": fn.__qualname__, "offset": self.offset, "reason": str(exc)})
        for fn, offset in self.cell_writes:
            self.escapes.append({"function": fn.__qualname__, "offset": offset,
                                 "reason": "alias written into a shared closure cell"})
        for fn, _, _ in self.returned.keys() & exposed:
            self.escapes.append({"function": fn.__qualname__, "offset": None, "reason": "receiver returned to external caller"})
        return {"contexts": len(self.queued), "argument_edges": len(self.calls),
                "literal_contexts": sum(bool(args) for args in self.arguments.values()),
                "return_aliases": len(self.returned), "heap_sites": len(self.heap_sites),
                "carrier_types": sorted({type(v).__qualname__ for v in self.records.values()}),
                "closure_functions": len(self.captures), "global_functions": len(self.globals),
                "escapes": self.escapes}

    def attribute(self, name, called=False, write=False):
        if type(name) is not str or name.startswith("__"):
            raise Escape("dynamic or reflective attribute")
        self.fields.add(name)
        cls = type(self.receiver)
        target = lookup(cls, name)
        if write:
            if any(name in vars(base) for base in cls.__mro__) or name in self.self_fields:
                raise Escape("attribute binding can change")
        elif type(target) is property:
            return self.result(target.fget, (0,), method=True)
        elif type(target) not in (*_SCALARS, FunctionType):
            raise Escape("custom descriptor")
        elif name in self.self_fields:
            return self.self_fields[name]
        elif name not in self.state and type(target) is FunctionType:
            if not called:
                raise Escape("bound method escapes")
            self.methods.add(target)
            return target
        return None

    def carrier(self, paths):
        if any(not route or route[0][0] != "attr" for route in paths.routes):
            raise Escape("unverified carrier attribute")
        owners = {route[0][1][0] for route in paths.routes}
        if len(owners) != 1:
            raise Escape("ambiguous carrier type")
        index, = owners
        return index, self.records[index]

    def carrier_read(self, paths, name, called):
        index, instance = self.carrier(paths)
        value = paths.read("attr", (index, name))
        if value:
            return value
        target = lookup(type(instance), name)
        if type(target) is FunctionType and called:
            state = dict(self.graph.nodes[index].references)["dict"]
            if name not in self.graph.nodes[state].value:
                return target
        raise Escape("unverified carrier attribute")

    def invoke(self, fn, target, marker, args, keywords, inputs):
        if tracked(marker):
            if type(target) is not FunctionType:
                raise Escape("indirect method call")
            args.insert(0, marker)
            if inputs:
                inputs = (UNKNOWN, *inputs)
        elif marker is not _NULL:
            raise Escape("unknown calling convention")
        if (target is builtins.getattr or target is builtins.hasattr) and len(args) in (2, 3):
            if direct(args[0]) and not any(map(tracked, args[1:])):
                result = self.attribute(args[1])
                return result if target is builtins.getattr else None
        if type(target) is not FunctionType:
            raise Escape("unresolved argument consumer")
        signature = target.__code__
        params = signature.co_varnames[:signature.co_argcount + signature.co_kwonlyargcount]
        positional = len(args) - len(keywords)
        slots = {}
        extras = signature.co_argcount + signature.co_kwonlyargcount
        for i, value in enumerate(args):
            if not tracked(value):
                continue
            if i < positional:
                if i >= signature.co_argcount:
                    if not signature.co_flags & inspect.CO_VARARGS:
                        raise Escape("variadic positional receiver")
                    join_into(slots, extras, value.under("index", i - signature.co_argcount))
                else:
                    join_into(slots, i, value)
            else:
                key = keywords[i - positional]
                if key not in params[signature.co_posonlyargcount:]:
                    if not signature.co_flags & inspect.CO_VARKEYWORDS:
                        raise Escape("variadic keyword receiver")
                    join_into(slots, extras + bool(signature.co_flags & inspect.CO_VARARGS), value.under("key", key))
                else:
                    join_into(slots, params.index(key), value)
        aliases = tuple(slots.items())
        self.calls.add((fn, self.offset, target, aliases))
        # Keep the target and argument identity proof separate. A receiver
        # alias never supplies a literal, even if the stack shape changed.
        arguments = bind_literals(signature, inputs, keywords) if inputs and len(inputs) == len(args) else {}
        for index in slots:
            arguments.pop(index, None)
        return self.result(target, aliases, arguments=arguments)

    def visit(self, fn, indices):
        code = fn.__code__
        if any(i >= len(code.co_varnames) for i, _ in indices):
            raise Escape("receiver outside positional parameters")
        if _REFLECT.intersection(code.co_names):
            raise Escape("frame reflection")
        captured = self.captures.get(fn, {})
        globals_ = self.globals.get(fn, {})
        if (captured or globals_) and any(type(v) is CodeType and (set(v.co_freevars).intersection(captured)
                                                                   or set(v.co_names).intersection(globals_)
                                                                   or any(type(x) is CodeType for x in v.co_consts))
                                         for v in code.co_consts):
            raise Escape("nested namespace capture")
        body = self.graph.nodes[self.ids[id(code)]].code
        facts = analyze(body, {}, arguments=self.arguments[self.current])
        live = facts.blocks
        blocks = {b.instructions[0].offset: b for b in body.blocks}
        states = {}
        todo = deque()

        def schedule(offset, aliases):
            if offset not in live:
                return
            changed = offset not in states
            previous = states.setdefault(offset, {})
            for name, value in aliases.items():
                changed |= join_into(previous, name, value)
            if changed:
                todo.append(offset)

        schedule(next(iter(blocks)), {code.co_varnames[i]: v for i, v in indices})
        while todo:
            block = blocks[todo.popleft()]
            local = states[block.instructions[0].offset].copy()
            exceptional = local.copy()
            stack = []
            for ins in block.instructions:
                self.offset = ins.offset
                op, arg = ins.opcode, ins.operand or 0
                key = ins.references[0].value if ins.references else None
                if op in ("RESUME", "NOP", "EXTENDED_ARG", "COPY_FREE_VARS", "MAKE_CELL"):
                    continue
                if op == "LOAD_GLOBAL":
                    value = fn.__globals__.get(key, fn.__builtins__.get(key))
                    if key in self.mutable.get(id(fn.__globals__), ()):
                        value = None
                    stack.append(globals_.get(key, value))
                    if arg & 1:
                        stack.append(_NULL)
                elif op == "LOAD_CONST":
                    stack.append(key)
                elif op == "PUSH_NULL":
                    stack.append(_NULL)
                elif op == "LOAD_DEREF":
                    stack.append(local.get(key) if key in code.co_cellvars else captured.get(key))
                elif op == "STORE_DEREF" and key in code.co_cellvars:
                    # Continue tracing local cell contents, even if a nested
                    # callable could observe this write after its creation.
                    value = stack.pop() if stack else None
                    if tracked(value):
                        self.cell_writes.add((fn, ins.offset))
                        local[key] = value
                        join_into(exceptional, key, value)
                    else:
                        local.pop(key, None)
                elif op in ("LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_LOAD_FAST"):
                    stack.extend(local.get(ref.value) for ref in ins.references)
                elif op in ("STORE_FAST", "STORE_FAST_LOAD_FAST", "STORE_FAST_STORE_FAST"):
                    for ref in ins.references[:2 if op == "STORE_FAST_STORE_FAST" else 1]:
                        item = stack.pop() if stack else None
                        if tracked(item):
                            local[ref.value] = item
                            join_into(exceptional, ref.value, item)
                        else:
                            local.pop(ref.value, None)
                    if op == "STORE_FAST_LOAD_FAST":
                        stack.append(local.get(ins.references[1].value))
                elif op == "COPY":
                    stack.append(stack[-arg] if arg <= len(stack) else None)
                elif op == "SWAP" and arg <= len(stack):
                    stack[-1], stack[-arg] = stack[-arg], stack[-1]
                elif op == "LOAD_ATTR":
                    owner = stack.pop() if stack else None
                    if direct(owner):
                        result = self.attribute(key, arg & 1)
                    elif tracked(owner):
                        self.heap_sites.add((fn, self.offset))
                        result = self.carrier_read(owner, key, arg & 1)
                    else:
                        result = None
                    stack.append(result)
                    if arg & 1:
                        stack.append(owner if type(result) is FunctionType else _NULL)
                elif op in ("STORE_ATTR", "DELETE_ATTR"):
                    owner = stack.pop() if stack else None
                    if direct(owner):
                        self.attribute(key, write=True)
                    elif tracked(owner):
                        raise Escape("write through captured carrier")
                    if op == "STORE_ATTR" and stack and tracked(stack.pop()):
                        raise Escape("receiver stored into object")
                elif op == "RETURN_VALUE" and stack and tracked(stack[-1]):
                    if code.co_flags & (inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR):
                        raise Escape("suspended return of receiver")
                    if join_into(self.returned, self.current, stack.pop()):
                        self.pending.extend(self.callers[self.current])
                elif op in ("CALL", "CALL_KW") and len(stack) >= arg + 2 + (op == "CALL_KW"):
                    keywords = stack.pop() if op == "CALL_KW" else ()
                    if type(keywords) is not tuple or len(keywords) > arg:
                        raise Escape("unknown keyword layout")
                    target, marker, *args = stack[-arg - 2:]
                    del stack[-arg - 2:]
                    if tracked(target):
                        if marker is not _NULL or direct(target):
                            raise Escape("receiver invoked indirectly")
                        _, instance = self.carrier(target)
                        marker, target = target, lookup(type(instance), "__call__")
                    if tracked(marker) or any(map(tracked, args)):
                        stack.append(self.invoke(fn, target, marker, args, keywords,
                                                 facts.call_inputs.get(ins.offset)))
                    else:
                        stack.append(None)
                elif op in ("BUILD_TUPLE", "BUILD_LIST", "BUILD_MAP", "BUILD_CONST_KEY_MAP"):
                    size = arg * 2 if op == "BUILD_MAP" else arg + (op == "BUILD_CONST_KEY_MAP")
                    items = stack[len(stack) - size:] if size <= len(stack) else stack.copy()
                    del stack[max(0, len(stack) - size):]
                    result = None
                    if any(map(tracked, items)):
                        self.heap_sites.add((fn, self.offset))
                        if len(items) != size:
                            raise Escape("incomplete container operands")
                        if op == "BUILD_MAP":
                            result = pack(zip(items[::2], items[1::2]))
                        elif op == "BUILD_CONST_KEY_MAP":
                            keys = items.pop()
                            if type(keys) is not tuple or len(keys) != arg:
                                raise Escape("unknown dictionary keys")
                            result = pack(zip(keys, items))
                        else:
                            result = pack(enumerate(items), sequence=True)
                    stack.append(result)
                elif op == "STORE_SUBSCR":
                    index = stack.pop() if stack else None
                    owner = stack.pop() if stack else None
                    value = stack.pop() if stack else None
                    if tracked(value):
                        name = repr(index) if type(index) in (str, int) else "<dynamic>"
                        raise Escape(f"receiver stored in potentially externally observable container at {name}")
                    if tracked(owner) or tracked(index):
                        raise Escape("write through container alias")
                elif op == "BINARY_SUBSCR":
                    index = stack.pop() if stack else None
                    owner = stack.pop() if stack else None
                    if tracked(owner):
                        self.heap_sites.add((fn, self.offset))
                    stack.append(subscript(owner, index))
                elif op in ("POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"):
                    if stack:
                        stack.pop()
                elif op == "IS_OP":
                    # Identity comparison neither invokes nor publishes either operand.
                    del stack[-2:]
                    stack.append(None)
                elif op in ("BINARY_OP", "POP_TOP"):
                    n = 1 if op == "POP_TOP" else 2
                    if any(map(tracked, stack[-n:])):
                        raise Escape(op)
                    del stack[-n:]
                    if n == 2:
                        stack.append(None)
                else:
                    if (any(map(tracked, stack))
                            or "FAST" in op and any(ref.value in local for ref in ins.references)):
                        raise Escape(op)
                    stack.clear()
            if any(map(tracked, stack)):
                raise Escape("receiver crosses block on operand stack")
            for successor in block.successors:
                schedule(successor, local)
            for handler in block.exception_targets:
                schedule(handler, exceptional)
