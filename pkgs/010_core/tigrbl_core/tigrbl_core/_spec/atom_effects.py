"""Conservative execution effects for linking canonical atom runs."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AtomEffects:
    reads: tuple[str, ...] = ("*",)
    writes: tuple[str, ...] = ("*",)
    may_suspend: bool = True
    may_raise: bool = True
    fusible: bool = False
    performs_io: bool = True
    mutates_external_state: bool = True
    requires_ordering: bool = True
