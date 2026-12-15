"""Local IR fusion and content-based storage, independent of object identity."""

from dataclasses import replace
from types import FunctionType
import zlib

from .ir import Effect, ReferenceKind


def fold_identities(body, instructions, namespace, writes, metrics):
    """Two immutable function bindings compared by identity need no code or pool slot."""
    boundaries = {block.instructions[0].offset for block in body.blocks}
    result = []
    for ins in instructions:
        if (ins.opcode == "IS_OP" and len(result) >= 2 and ins.offset not in boundaries
                and result[-1].offset not in boundaries
                and all(op.opcode == "LOAD_GLOBAL" and not op.operand & 1 for op in result[-2:])):
            names = [next(r.value for r in op.references if r.kind is ReferenceKind.NAME)
                     for op in result[-2:]]
            if all(name not in writes and type(namespace.get(name)) is FunctionType for name in names):
                left, right = (namespace[name] for name in names)
                ins = replace(ins, offset=result[-2].offset, opcode="STATIC_IDENTITY",
                              operand=int(left is right) ^ ins.operand, effects=Effect.NONE, stack_delta=1)
                del result[-2:]
                metrics["identity_comparisons"] += 1
        result.append(ins)
    return result


def fuse(body, instructions, metrics):
    boundaries = {block.instructions[0].offset for block in body.blocks}
    result = []
    for ins in instructions:
        if (ins.opcode == "IMPORT_CAPTURED" and len(result) >= 2
                and ins.offset not in boundaries and result[-1].offset not in boundaries
                and all(op.opcode == "LOAD_CONST" and op.effects == Effect.NONE for op in result[-2:])):
            # The resolver has already consumed the level and from-list. Neither
            # constant is observed at runtime. Preserve the block's entry label.
            ins = replace(ins, offset=result[-2].offset, opcode="LOAD_NAMESPACE",
                          stack_delta=sum(op.stack_delta for op in result[-2:]) + ins.stack_delta)
            del result[-2:]
            metrics["fused_imports"] += 1
        result.append(ins)
    return result


class Payloads:
    """Coalesce storage only. Equal captured objects can still have distinct identities."""

    def __init__(self, metrics):
        self.entries = {}
        self.metrics = metrics

    def add(self, raw):
        if raw in self.entries:
            self.metrics["shared_bytes"] += len(raw)
            return self.entries[raw]
        stored = zlib.compress(raw, 9) if len(raw) >= 512 else raw
        if len(stored) + 64 >= len(raw):
            stored = raw
        label = f"payload_{len(self.entries)}"
        self.entries[raw] = label, stored
        self.metrics["payload_bytes"] += len(raw)
        self.metrics["stored_bytes"] += len(stored)
        return label, stored

    def declarations(self, quote):
        return "".join(f"static const char {label}[] = {quote(data)};\n"
                       for label, data in self.entries.values())
