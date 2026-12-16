"""Payload fragments with bounded out-of-order reassembly per session."""

from struct import Struct
from time import monotonic

_HEADER = Struct("!QII")


class Fragments:
    def __init__(self, spec, encode, clock=monotonic):
        self.spec, self.encode, self.clock = spec, encode, clock
        self.pending = {}
        self.sequence = 0
        self.used = 0
        self.capacity = spec.max_payload - _HEADER.size

    def feed(self, data):
        if self.encode:
            if len(data) > self.spec.max_bytes:
                raise ValueError("message too large")
            sequence = self.sequence
            self.sequence += 1
            return tuple(
                _HEADER.pack(sequence, i, len(data)) + data[i : i + self.capacity]
                for i in range(0, max(1, len(data)), self.capacity)
            )
        now = self.clock()
        for key, (expires, _, parts) in list(self.pending.items()):
            if expires <= now:
                self.used -= sum(map(len, parts.values()))
                del self.pending[key]
        if not _HEADER.size <= len(data) <= self.spec.max_payload:
            raise ValueError("invalid fragment size")
        key, offset, total = _HEADER.unpack_from(data)
        payload = data[_HEADER.size :]
        if (
            total > self.spec.max_bytes
            or offset % self.capacity
            or offset >= max(total, 1)
            or len(payload) != min(self.capacity, total - offset)
        ):
            raise ValueError("invalid fragment range")
        if key not in self.pending:
            if len(self.pending) >= self.spec.max_pending:
                raise ValueError("too many pending messages")
            self.pending[key] = (now + self.spec.timeout_ms / 1000, total, {})
        _, expected, parts = self.pending[key]
        if total != expected or offset in parts and parts[offset] != payload:
            raise ValueError("conflicting fragment")
        if offset not in parts:
            if self.used + len(payload) > self.spec.max_bytes:
                raise ValueError("reassembly limit exceeded")
            self.used += len(payload)
            parts[offset] = payload
        if len(parts) == max(1, (total + self.capacity - 1) // self.capacity):
            del self.pending[key]
            self.used -= total
            return (b"".join(parts[i] for i in sorted(parts)),)
        return ()

    def flush(self):
        return ()

    def finish(self):
        if self.pending:
            raise ValueError("incomplete fragments")
        return ()

    def abort(self):
        self.pending.clear()
        self.used = 0
