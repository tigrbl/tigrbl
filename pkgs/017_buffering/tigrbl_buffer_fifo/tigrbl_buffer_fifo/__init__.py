from collections import deque
from typing import Generic, TypeVar

from tigrbl_buffer_base import BufferCapabilities

T = TypeVar("T")
CAPABILITIES = BufferCapabilities("fifo", backpressure=True)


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


def link(spec):
    return lambda: BoundedFIFO(spec.max_records, spec.max_bytes)
