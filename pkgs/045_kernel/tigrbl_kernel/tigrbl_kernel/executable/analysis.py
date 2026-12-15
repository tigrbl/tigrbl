"""Conservative CPython 3.13 value flow. Never call application code during analysis."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from types import FunctionType
import inspect
import operator

from .ir import Effect


from .values import Names, UNKNOWN, merge, join, string_product, string_substitution

_NULL = object()


@dataclass(frozen=True, slots=True)
class DirectCall:
    target: FunctionType
    offset: int


def bind_literals(code, values, keywords):
    """Track only named parameters with a known immutable argument."""
    positional = len(values) - len(keywords)
    if positional < 0:
        return {}
    bound = dict(enumerate(values[:min(positional, code.co_argcount)]))
    parameters = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
    for key, value in zip(keywords, values[positional:]):
        if key not in parameters:
            continue
        index = parameters.index(key)
        if index < code.co_posonlyargcount or index in bound:
            return {}
        bound[index] = value
    return {i: v for i, v in bound.items() if type(v) is Names or literal(v) is not UNKNOWN}


def context_key(target, args):
    # Distinguish bool/int and signed zero, and deduplicate recomputed strings.
    return id(target), tuple((i, type(v), v if type(v) in (str, Names) else id(v))
                             for i, v in sorted(args.items()))


def literal(value):
    return value if type(value) in (bool, int, str, bytes, float, type(None)) else UNKNOWN


@dataclass
class Facts:
    blocks: set = field(default_factory=set)
    branches: dict = field(default_factory=dict)
    calls: dict = field(default_factory=dict)
    call_loads: dict = field(default_factory=dict)
    call_inputs: dict = field(default_factory=dict)
    variants: dict = field(default_factory=dict)
    literals: dict = field(default_factory=dict)
    returns: dict = field(default_factory=dict)
    effects: Effect = Effect.NONE

    def result(self):
        first = next(iter(self.returns.values()), UNKNOWN)
        for value in self.returns.values():
            first = join(first, value)
        return first


def iteration_inputs(body):
    """Recover finite string columns of immutable tuple iterators on FOR_ITER fallthrough."""
    incoming = {}
    for block in body.blocks:
        for target in (*block.successors, *block.exception_targets):
            incoming.setdefault(target, []).append(block)
    result = {}
    for block in body.blocks:
        if len(block.instructions) != 1 or block.instructions[0].opcode != "FOR_ITER":
            continue
        if len(block.successors) != 2:
            continue
        header = block.instructions[0].offset
        entry = block.successors[1]
        if len(incoming.get(entry, ())) != 1:
            continue
        sources = [b for b in incoming.get(header, ()) if b.instructions[-1].offset < header]
        if len(sources) != 1:
            continue
        ops = sources[0].instructions
        if len(ops) < 2 or ops[-1].opcode != "GET_ITER" or ops[-2].opcode != "LOAD_CONST":
            continue
        rows = ops[-2].references[0].value
        if type(rows) is not tuple or not 0 < len(rows) <= 32:
            continue
        if all(type(item) is str for item in rows):
            result[entry] = [Names(frozenset(rows))]
        elif all(type(row) is tuple for row in rows):
            result[entry] = [rows]
    return result


def analyze(body, namespace, mutable=(), summaries=None, arguments=None, specialize_call=None):
    """Join local values at every predecessor. Forget the operand stack at joins."""
    facts = Facts()
    if body.python_version != (3, 13) or not body.blocks:
        return facts
    blocks = {b.instructions[0].offset: b for b in body.blocks}
    start = next(iter(blocks))
    inputs = {start: dict(arguments or {})}
    work = deque([start])
    iterations = iteration_inputs(body) if {"__import__", "eval", "exec"}.intersection(body.source.co_names) else {}

    def schedule(target, state):
        if target in inputs:
            state = merge(inputs[target], state)
            if len(state) == len(inputs[target]) and all(inputs[target][k] is v for k, v in state.items()):
                return
        inputs[target] = state.copy()
        work.append(target)

    while work:
        offset = work.popleft()
        facts.blocks.add(offset)
        block = blocks[offset]
        local = inputs[offset].copy()
        stack = list(iterations.get(offset, ()))

        def pop():
            return stack.pop() if stack else UNKNOWN

        for position, ins in enumerate(block.instructions):
            op, arg = ins.opcode, ins.operand or 0
            ref = ins.references[0].value if ins.references else None
            facts.effects |= ins.effects
            if op in ("RESUME", "EXTENDED_ARG", "NOP"):
                continue
            if op == "LOAD_CONST":
                stack.append(literal(ref))
            elif op == "UNPACK_SEQUENCE":
                rows = pop()
                if type(rows) is tuple and all(len(row) == arg for row in rows):
                    for column in reversed(list(zip(*rows))):
                        stack.append(Names(frozenset(column)) if all(type(x) is str for x in column) else UNKNOWN)
                else:
                    stack.clear()
            elif op == "LOAD_GLOBAL":
                target = namespace.get(ref) if ref not in mutable else None
                stack.append(DirectCall(target, ins.offset) if type(target) is FunctionType and arg & 1 else UNKNOWN)
                if arg & 1:
                    stack.append(_NULL)
            elif op == "PUSH_NULL":
                stack.append(_NULL)
            elif op in ("LOAD_FAST", "LOAD_FAST_CHECK"):
                value = local.get(arg, UNKNOWN)
                stack.append(value)
                facts.literals.pop(ins.offset, None)
                if type(value) is Names or literal(value) is not UNKNOWN:
                    facts.literals[ins.offset] = value
            elif op == "LOAD_FAST_LOAD_FAST":
                stack.extend(local.get(i, UNKNOWN) for i in (arg >> 4, arg & 15))
            elif op in ("STORE_FAST", "STORE_FAST_LOAD_FAST", "STORE_FAST_STORE_FAST"):
                indices = (arg,) if op == "STORE_FAST" else (arg >> 4,)
                if op == "STORE_FAST_STORE_FAST":
                    indices = (arg >> 4, arg & 15)
                for index in indices:
                    value = pop()
                    if value is UNKNOWN:
                        local.pop(index, None)
                    else:
                        local[index] = value
                if op == "STORE_FAST_LOAD_FAST":
                    stack.append(local.get(arg & 15, UNKNOWN))
            elif op in ("CALL", "CALL_KW"):
                keywords = ()
                if op == "CALL_KW":
                    pop()
                    prev = block.instructions[position - 1] if position else None
                    if prev is None or prev.opcode != "LOAD_CONST":
                        stack.clear()
                    else:
                        keywords = prev.references[0].value
                target = UNKNOWN
                facts.call_inputs.pop(ins.offset, None)
                if len(stack) >= arg + 2:
                    if stack[-arg - 1] is _NULL:
                        target = stack[-arg - 2]
                    values = stack[-arg:] if arg else ()
                    if any(type(v) is Names or literal(v) is not UNKNOWN for v in values):
                        facts.call_inputs[ins.offset] = tuple(values)
                    del stack[-arg - 2:]
                else:
                    stack.clear()
                facts.calls.pop(ins.offset, None)
                facts.call_loads.pop(ins.offset, None)
                if type(target) is DirectCall:
                    fn = target.target
                    facts.calls[ins.offset] = fn
                    facts.call_loads[ins.offset] = target.offset
                    result = (summaries or {}).get(id(fn), UNKNOWN)
                    facts.variants.pop(target.offset, None)
                    if specialize_call is not None:
                        args = bind_literals(fn.__code__, values, keywords)
                        summary = specialize_call(fn, args)
                        if summary is not None:
                            facts.effects |= summary.effects
                            if summary.specialized:
                                facts.variants[target.offset] = (fn, args)
                            if not fn.__code__.co_flags & (inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR | inspect.CO_COROUTINE):
                                result = summary.value
                    stack.append(result)
                else:
                    stack.append(UNKNOWN)
            elif op == "LOAD_ATTR":
                pop()
                stack.extend([UNKNOWN] * (1 + (arg & 1)))
            elif op == "FORMAT_SIMPLE":
                value = pop()
                stack.append(value if type(value) in (Names, str) else UNKNOWN)
            elif op == "BUILD_STRING":
                parts = [pop() for _ in range(arg)]
                stack.append(string_product(reversed(parts)))
            elif op in ("BINARY_SUBSCR", "BINARY_OP"):
                right, left = pop(), pop()
                if op == "BINARY_OP" and arg == 0:
                    stack.append(string_product((left, right)))
                elif op == "BINARY_OP" and arg == 6:
                    stack.append(string_substitution(left, right))
                else:
                    stack.append(UNKNOWN)
            elif op == "COMPARE_OP":
                right, left = literal(pop()), literal(pop())
                compare = (operator.lt, operator.le, operator.eq, operator.ne, operator.gt, operator.ge)
                index = arg >> 5
                value = UNKNOWN
                if left is not UNKNOWN and right is not UNKNOWN and index < len(compare):
                    try:
                        value = compare[index](left, right)
                    except (TypeError, ValueError, OverflowError):
                        pass
                stack.append(value)
            elif op == "IS_OP":
                right, left = literal(pop()), literal(pop())
                if left is UNKNOWN or right is UNKNOWN or (type(left) not in (type(None), bool)
                                                         and type(right) not in (type(None), bool)):
                    stack.append(UNKNOWN)
                else:
                    stack.append((left is right) != bool(arg))
            elif op in ("TO_BOOL", "UNARY_NOT"):
                value = literal(pop())
                stack.append(UNKNOWN if value is UNKNOWN else bool(value) != (op == "UNARY_NOT"))
            elif op.startswith("POP_JUMP_IF_"):
                facts.branches.pop(ins.offset, None)
                value = literal(pop())
                if value is not UNKNOWN:
                    predicate = {"TRUE": bool(value), "FALSE": not value,
                                 "NONE": value is None, "NOT_NONE": value is not None}
                    kind = op.removeprefix("POP_JUMP_IF_")
                    if kind in predicate:
                        facts.branches[ins.offset] = predicate[kind]
            elif op in ("RETURN_CONST", "RETURN_VALUE"):
                value = ref if op == "RETURN_CONST" else pop()
                facts.returns[ins.offset] = value if type(value) is Names else literal(value)
            elif op == "POP_TOP":
                pop()
            else:
                stack.clear()
                if "FAST" in op or op in ("MAKE_CELL", "STORE_DEREF", "DELETE_DEREF"):
                    local.clear()
        last = block.instructions[-1]
        for successor in block.successors:
            if last.offset in facts.branches and len(block.successors) == 2:
                if (successor == last.target) != facts.branches[last.offset]:
                    continue
            schedule(successor, local)
        for handler in block.exception_targets:
            schedule(handler, {})
    return facts


@dataclass(slots=True)
class ExecutionContext:
    # Function identity also distinguishes shared code with different cells,
    # defaults or globals. Only proven immutable arguments enter the key.
    function: object
    body: object
    arguments: dict
    value: object = UNKNOWN
    effects: Effect = Effect.NONE
    specialized: bool = False
    facts: Facts | None = None


class Analysis:
    """Solve reachable call contexts and their return/effect summaries together."""

    def __init__(self, nodes, writes, host):
        self.nodes = nodes
        self.writes = writes
        self.host = host
        self.contexts = {}
        self.states = {}
        self.callers = defaultdict(set)
        self.metrics = Counter()

    def resolve(self, fn, body):
        return self.contextual(fn, body)

    def contextual(self, fn, body, arguments=None):
        pending = deque()
        queued = set()

        def enqueue(key):
            if key not in queued:
                queued.add(key)
                pending.append(key)

        def demand(target, graph, args):
            key = context_key(target, args)
            if key not in self.states:
                if args:
                    variants = self.contexts.setdefault(id(target), {})
                    if len(variants) >= 32:
                        # Retain a generic body for further argument combinations.
                        self.metrics["widened_calls"] += 1
                        return demand(target, graph, {})
                    variants[key] = None
                self.states[key] = ExecutionContext(target, graph, args)
                self.metrics["execution_contexts"] += 1
                enqueue(key)
            return key

        def consume(target, args):
            node = self.nodes.get(id(target.__code__))
            if node is None or id(target) in self.host:
                return None
            if id(target) not in self.nodes:
                args = {}
            child = demand(target, node.code, args)
            if current not in self.callers[child]:
                self.callers[child].add(current)
                self.metrics["context_edges"] += 1
            return self.states[child]

        root = demand(fn, body, arguments or {})
        while pending:
            current = pending.popleft()
            queued.remove(current)
            state = self.states[current]
            namespace = state.function.__globals__
            writes = self.writes.get(id(namespace), ())
            facts = analyze(state.body, namespace, writes, arguments=state.arguments,
                            specialize_call=consume)
            changed = False
            if state.arguments:
                base = analyze(state.body, namespace, writes)
                dynamic = {"eval", "exec", "compile", "__import__", "globals"}.intersection(
                    state.body.source.co_names)
                if (facts.variants or facts.branches.keys() - base.branches.keys()
                        or dynamic and facts.literals.keys() - base.literals.keys()
                        or base.result() is UNKNOWN and facts.result() is not UNKNOWN):
                    if not state.specialized:
                        changed = state.specialized = True
                    self.contexts[current[0]][current] = facts
            if state.facts is not None:
                self.metrics["context_revisits"] += 1
            state.facts = facts
            if state.value is UNKNOWN and facts.result() is not UNKNOWN:
                state.value = facts.result()
                changed = True
            if facts.effects & ~state.effects:
                state.effects |= facts.effects
                changed = True
            if changed:
                for caller in self.callers[current]:
                    enqueue(caller)
        return self.states[root].facts
