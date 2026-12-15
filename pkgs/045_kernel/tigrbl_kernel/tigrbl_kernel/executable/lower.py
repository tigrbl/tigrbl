"""Lower CPython code to executable IR without consulting application semantics."""

import dis
import sys
from types import CodeType

from .ir import Block, CodeGraph, Effect, ExceptionRegion, Instruction, Reference, ReferenceKind


_JUMPS = frozenset((*dis.hasjabs, *dis.hasjrel, *getattr(dis, "hasjump", ())))
_STOPS = frozenset(("RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS", "RERAISE"))
_UNCONDITIONAL_JUMPS = frozenset((
    "JUMP", "JUMP_NO_INTERRUPT", "JUMP_FORWARD", "JUMP_BACKWARD",
    "JUMP_BACKWARD_NO_INTERRUPT", "JUMP_ABSOLUTE",
))
_INDEXED_OPERANDS = (
    (frozenset(dis.hasconst), ReferenceKind.CONSTANT),
    (frozenset(dis.hasname), ReferenceKind.NAME),
    (frozenset(dis.hasfree), ReferenceKind.CLOSURE),
    (frozenset(dis.haslocal), ReferenceKind.LOCAL),
)
_PAIRED_LOCALS = frozenset((
    "LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW",
    "STORE_FAST_LOAD_FAST", "STORE_FAST_STORE_FAST",
))


def _effects(opcode: str) -> Effect:
    if opcode in {"NOP", "LOAD_CONST", "COPY", "SWAP", "RETURN_CONST", *_UNCONDITIONAL_JUMPS}:
        return Effect.NONE
    if opcode in {"LOAD_FAST", "LOAD_FAST_CHECK", "RAISE_VARARGS", "RERAISE"}:
        return Effect.RAISE
    if opcode in {"YIELD_VALUE", "RETURN_GENERATOR"}:
        return Effect.SUSPEND
    # Refcounts, descriptors, callbacks and finalizers can run Python even
    # when an opcode appears to be a simple read or assignment.
    return Effect.CONSERVATIVE


def _references(code: CodeType, item: dis.Instruction, target: int | None) -> tuple[Reference, ...]:
    if target is not None:
        return (Reference(ReferenceKind.TARGET, target),)
    if item.opname in _PAIRED_LOCALS:
        return tuple(
            Reference(ReferenceKind.LOCAL, code.co_varnames[index])
            for index in (item.arg >> 4, item.arg & 15)
        )
    for opcodes, kind in _INDEXED_OPERANDS:
        if item.opcode in opcodes:
            return (Reference(kind, item.argval),)
    return ()


def _delta(item: dis.Instruction, *, jump: bool | None = None) -> int:
    operands = () if item.arg is None else (item.arg,)
    return dis.stack_effect(item.opcode, *operands, jump=jump)


def lower_code(code: CodeType) -> CodeGraph:
    """Keep original opcode flags and resolve references and control-flow edges."""
    if sys.implementation.name != "cpython":
        raise ValueError("Executable lowering requires CPython bytecode")
    bytecode = dis.Bytecode(code)
    source = tuple(bytecode)
    handlers = tuple(
        ExceptionRegion(entry.start, entry.end, entry.target, entry.depth, entry.lasti)
        for entry in getattr(bytecode, "exception_entries", ())
    )
    if not source:
        return CodeGraph(sys.version_info[:2], code, (), handlers)

    offsets = {item.offset for item in source}
    starts = {source[0].offset}
    for region in handlers:
        if region.target not in offsets:
            raise ValueError(f"Invalid exception target {region.target} in {code.co_name}")
        starts.update({region.start, region.end, region.target} & offsets)
    decoded = []
    for index, item in enumerate(source):
        target = None
        if item.opcode in _JUMPS:
            if item.argval not in offsets:
                raise ValueError(f"Invalid branch target {item.argval} in {code.co_name}")
            target = item.argval
            starts.add(target)
        if (target is not None or item.opname in _STOPS) and index + 1 < len(source):
            starts.add(source[index + 1].offset)
        unconditional = item.opname in _UNCONDITIONAL_JUMPS
        decoded.append(Instruction(
            item.offset, item.opcode, item.opname, item.arg, _references(code, item, target),
            target, _effects(item.opname),
            _delta(item, jump=unconditional if target is not None else None),
            _delta(item, jump=True) if target is not None else None,
        ))

    blocks = []
    start = 0
    for end in range(1, len(decoded) + 1):
        if end < len(decoded) and decoded[end].offset not in starts:
            continue
        first, last = decoded[start], decoded[end - 1]
        successors = [] if last.target is None else [last.target]
        if end < len(decoded) and last.opcode not in _STOPS | _UNCONDITIONAL_JUMPS:
            if decoded[end].offset not in successors:
                successors.append(decoded[end].offset)
        exception_targets = tuple(
            dict.fromkeys(region.target for region in handlers if region.start <= first.offset < region.end)
        )
        blocks.append(Block(tuple(decoded[start:end]), tuple(successors), exception_targets))
        start = end
    return CodeGraph(sys.version_info[:2], code, tuple(blocks), handlers)


def rebuild_python_code(graph: CodeGraph) -> CodeType:
    """Reference backend for bytecode parity checks on the originating CPython."""
    if graph.python_version != sys.version_info[:2]:
        raise ValueError("The executable graph's CPython version does not match")
    bytecode = bytearray(len(graph.source.co_code))
    for block in graph.blocks:
        for instruction in block.instructions:
            bytecode[instruction.offset] = instruction.opcode_number
            bytecode[instruction.offset + 1] = (instruction.operand or 0) & 255
    return graph.source.replace(co_code=bytes(bytecode))
