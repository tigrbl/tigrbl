"""Single-owner bounded retention. Readers hold offsets, never copies of the backlog."""

from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Entry(Generic[T]):
    offset: int
    timestamp: int
    value: T
    size: int
    checkpoint: bool


@dataclass(slots=True)
class Cursor:
    offset: int
    dropped: int = 0
    waiting: bool = False
    discontinuity: bool = False


@dataclass(frozen=True, slots=True)
class BufferCapabilities:
    kind: str
    bounded_records: bool = True
    bounded_bytes: bool = True
    replay: bool = False
    checkpoints: bool = False
    multiple_readers: bool = False
    age_eviction: bool = False
    backpressure: bool = False
