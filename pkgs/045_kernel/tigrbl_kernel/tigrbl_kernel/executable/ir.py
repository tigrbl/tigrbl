"""Versioned Python input for later, semantics-preserving lowering passes."""

from dataclasses import dataclass
from enum import Enum, IntFlag, auto
from types import CodeType


class Effect(IntFlag):
    NONE = 0
    RAISE = auto()
    CALL_PYTHON = auto()
    MUTATE = auto()
    SUSPEND = auto()
    CONSERVATIVE = RAISE | CALL_PYTHON | MUTATE | SUSPEND


class ReferenceKind(Enum):
    CONSTANT = "constant"
    NAME = "name"
    LOCAL = "local"
    CLOSURE = "closure"
    TARGET = "target"


@dataclass(frozen=True, slots=True)
class Reference:
    kind: ReferenceKind
    value: object


@dataclass(frozen=True, slots=True)
class Instruction:
    offset: int
    opcode_number: int
    opcode: str
    operand: int | None
    references: tuple[Reference, ...]
    target: int | None
    effects: Effect
    stack_delta: int
    taken_stack_delta: int | None


@dataclass(frozen=True, slots=True)
class Block:
    instructions: tuple[Instruction, ...]
    successors: tuple[int, ...]
    exception_targets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ExceptionRegion:
    start: int
    end: int
    target: int
    stack_depth: int
    push_last_instruction: bool


@dataclass(frozen=True, slots=True)
class CodeGraph:
    python_version: tuple[int, int]
    source: CodeType
    blocks: tuple[Block, ...]
    handlers: tuple[ExceptionRegion, ...]
