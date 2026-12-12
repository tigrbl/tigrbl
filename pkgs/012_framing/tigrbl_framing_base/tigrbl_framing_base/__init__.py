"""Shared framing contracts and per-reader buffering. No provider imports."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, ClassVar

DEFAULT_MAX_RECORD_BYTES = 3 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class FramingCapabilities:
    kind: str
    incremental: bool = False
    carrier_unit: bool = False
    structured: bool = False
    supports_decode: bool = True


@dataclass(frozen=True, slots=True)
class FramingPlan:
    spec: Any
    limit: int
    provider: type[ByteFramer]

    @property
    def capabilities(self):
        return self.provider.capabilities

    def new_framer(self) -> ByteFramer:
        return self.provider(self)


@dataclass(frozen=True, slots=True)
class StructuredFraming:
    capabilities: FramingCapabilities
    encode: Callable
    decode: Callable | None
    new_decoder: Callable | None = None


class ByteFramer(ABC):
    capabilities: ClassVar[FramingCapabilities]
    spec_type: ClassVar[type]

    @classmethod
    def link(cls, spec, max_record_bytes=DEFAULT_MAX_RECORD_BYTES):
        if not isinstance(spec, cls.spec_type):
            raise TypeError(f"expected {cls.spec_type.__name__}")
        limit = min(
            max_record_bytes, getattr(spec, "max_record_bytes", max_record_bytes)
        )
        if limit <= 0:
            raise ValueError("invalid record limit")
        return FramingPlan(spec, cls.record_limit(spec, limit), cls)

    @staticmethod
    def record_limit(spec, limit):
        return limit

    def __init__(self, plan):
        self.spec = plan.spec
        self.limit = plan.limit
        self._pending = bytearray()

    @property
    def remainder(self):
        return bytes(self._pending)

    def _check(self, size):
        if size > self.limit:
            raise ValueError("record exceeds maximum size")

    @abstractmethod
    def frame(self, body: bytes) -> bytes: ...

    @abstractmethod
    def feed(self, chunk: bytes) -> list[bytes]: ...

    def finish(self):
        if self._pending:
            self.abort()
            raise ValueError("incomplete record")
        return []

    def abort(self):
        self._pending.clear()


class SizedFramer(ByteFramer):
    """Drain records whose prefix or fixed width determines their size."""

    @abstractmethod
    def _prefix(self, data, pos): ...

    def feed(self, chunk):
        data = self._pending
        data.extend(chunk)
        out = []
        pos = 0
        try:
            while pos < len(data):
                prefix = self._prefix(data, pos)
                if prefix is None:
                    break
                width, size = prefix
                self._check(size)
                end = pos + width + size
                if end > len(data):
                    break
                out.append(bytes(data[pos + width : end]))
                pos = end
        except ValueError:
            self.abort()
            raise
        del data[:pos]
        return out
