from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class CodecRegistrySpec(SerdeMixin):
    """Ordered, explicit registrations local to a single application."""

    entries: tuple[tuple[str, CodecSpec], ...] = ()

    def __post_init__(self):
        if len(dict(self.entries)) != len(self.entries):
            raise ValueError("duplicate registry key")
        for key, value in self.entries:
            if not key or not isinstance(value, CodecSpec):
                raise ValueError("invalid codec registration")

    def resolve(self, key: str) -> CodecSpec:
        for name, value in self.entries:
            if name == key:
                return value
        raise KeyError(key)
