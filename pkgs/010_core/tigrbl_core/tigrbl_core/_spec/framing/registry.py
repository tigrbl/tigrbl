from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .record.record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class FramingRegistrySpec(SerdeMixin):
    """Ordered, explicit registrations local to a single application."""

    entries: tuple[tuple[str, RecordFramingSpec], ...] = ()

    def __post_init__(self):
        if len(dict(self.entries)) != len(self.entries):
            raise ValueError("duplicate registry key")
        for key, value in self.entries:
            if not key or not isinstance(value, RecordFramingSpec):
                raise ValueError("invalid framing registration")

    def resolve(self, key: str) -> RecordFramingSpec:
        for name, value in self.entries:
            if name == key:
                return value
        raise KeyError(key)
