"""Single-owner bounded retention. Readers hold offsets, never copies of the backlog."""

from collections import deque
from dataclasses import dataclass
from time import monotonic_ns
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


class RingBuffer(Generic[T]):
    def __init__(self, max_records, max_bytes, max_age_ms=None, *, clock=monotonic_ns):
        if min(max_records, max_bytes) <= 0 or (
            max_age_ms is not None and max_age_ms <= 0
        ):
            raise ValueError("positive buffer limits required")
        self.max_records = max_records
        self.max_bytes = max_bytes
        self.age = None if max_age_ms is None else max_age_ms * 1_000_000
        self.clock = clock
        self.entries: deque[Entry[T]] = deque()
        self.end = self.bytes_used = 0
        self.header: Entry[T] | None = None

    def trim(self):
        cutoff = None if self.age is None else self.clock() - self.age
        while self.entries and (
            len(self.entries) > self.max_records
            or self.bytes_used > self.max_bytes
            or (cutoff is not None and self.entries[0].timestamp < cutoff)
        ):
            self.bytes_used -= self.entries.popleft().size

    def append(self, value: T, *, size: int, checkpoint=False, initialization=False):
        if size < 0 or (initialization and size > self.max_bytes):
            raise ValueError("invalid initialization or entry size")
        entry = Entry(self.end, self.clock(), value, size, checkpoint)
        self.end += 1
        if initialization:
            self.entries.clear()
            self.header = entry
            self.bytes_used = size
        else:
            self.entries.append(entry)
            self.bytes_used += size
            self.trim()
        return entry

    def cursor(self, *, replay=False):
        self.trim()
        if replay:
            for entry in reversed(self.entries):
                if entry.checkpoint:
                    return Cursor(entry.offset)
        return Cursor(self.end, waiting=replay)

    def read(self, cursor: Cursor, *, max_age_ms=None) -> Entry[T] | None:
        self.trim()
        cursor.discontinuity = False
        if self.header and cursor.offset <= self.header.offset:
            cursor.dropped += self.header.offset - cursor.offset
            cursor.discontinuity = cursor.offset != self.header.offset
            cursor.offset = self.header.offset + 1
            cursor.waiting = False
            return self.header
        first = self.end - len(self.entries)
        if cursor.offset >= self.end:
            return None
        gap = cursor.offset < first or cursor.waiting
        stale = (
            not gap
            and max_age_ms is not None
            and (
                self.clock() - self.entries[cursor.offset - first].timestamp
                > max_age_ms * 1_000_000
            )
        )
        if gap or stale:
            start = next(
                (
                    e.offset
                    for e in reversed(self.entries)
                    if e.checkpoint and e.offset >= cursor.offset
                ),
                None,
            )
            if start is None and gap:
                cursor.dropped += self.end - cursor.offset
                cursor.offset = self.end
                cursor.waiting = True
                return None
            if start is not None and (gap or start > cursor.offset):
                cursor.dropped += start - cursor.offset
                cursor.offset = start
                cursor.discontinuity = True
                cursor.waiting = False
        item = self.entries[cursor.offset - first]
        cursor.offset += 1
        return item


class BoundedFIFO(Generic[T]):
    """Lossless queue. The producer must retry when full."""

    def __init__(self, max_records, max_bytes):
        if min(max_records, max_bytes) <= 0:
            raise ValueError("positive buffer limits required")
        self.max_records, self.max_bytes = max_records, max_bytes
        self.items = deque()
        self.bytes_used = 0

    def append(self, value: T, *, size: int):
        if not 0 <= size <= self.max_bytes:
            raise ValueError("invalid item size")
        if (
            len(self.items) >= self.max_records
            or self.bytes_used + size > self.max_bytes
        ):
            raise BlockingIOError("buffer full")
        self.items.append((value, size))
        self.bytes_used += size

    def popleft(self) -> T:
        value, size = self.items.popleft()
        self.bytes_used -= size
        return value
