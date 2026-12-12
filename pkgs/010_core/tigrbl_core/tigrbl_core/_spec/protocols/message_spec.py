from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class ProtocolMessageSpec(SerdeMixin):
    name: str
    schema: str
    direction: str = "both"
    terminal: bool = False
