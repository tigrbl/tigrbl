"""Declarative catalog metadata. Unknown implementations are opaque."""
from dataclasses import dataclass
from enum import StrEnum
from collections.abc import Callable

from .atom_effects import AtomEffects


class AtomLifetime(StrEnum):
    APPLICATION = "application"
    CONNECTION = "connection"
    SESSION = "session"
    REQUEST = "request"
    STREAM = "stream"
    RECORD = "record"
    INVOCATION = "invocation"


@dataclass(frozen=True, slots=True)
class AtomCompilationSpec:
    bindable: bool = False
    inlineable: bool = False
    eliminable: bool = False
    requires_materialization: bool = True
    lowering: Callable | None = None


@dataclass(frozen=True, slots=True)
class AtomSpec:
    name: str
    anchor: str
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    effects: AtomEffects = AtomEffects()
    lifetime: AtomLifetime = AtomLifetime.INVOCATION
    compilation: AtomCompilationSpec = AtomCompilationSpec()
