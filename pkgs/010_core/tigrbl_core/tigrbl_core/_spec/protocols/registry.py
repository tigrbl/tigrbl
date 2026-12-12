from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .subprotocol_spec import SubprotocolSpec


@dataclass(frozen=True, slots=True)
class ProtocolRegistrySpec(SerdeMixin):
    """Ordered, explicit registrations local to a single application."""

    entries: tuple[tuple[str, SubprotocolSpec], ...] = ()

    def __post_init__(self):
        if len(dict(self.entries)) != len(self.entries):
            raise ValueError("duplicate registry key")
        for key, value in self.entries:
            if not key or not isinstance(value, SubprotocolSpec):
                raise ValueError("invalid protocol registration")

    def resolve(self, key: str) -> SubprotocolSpec:
        for name, value in self.entries:
            if name == key:
                return value
        raise KeyError(key)
