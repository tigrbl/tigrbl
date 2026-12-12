from __future__ import annotations

from dataclasses import dataclass, field

from ..framing.compatibility import BytesFramingSpec, FramingSpec
from ..serde import SerdeMixin
from .exchange import Exchange


@dataclass(frozen=True, slots=True)
class MessageBindingSpec(SerdeMixin):
    proto: str
    topic: str
    exchange: Exchange = "fire_and_forget"
    framing: FramingSpec = field(default_factory=BytesFramingSpec)


@dataclass(frozen=True, slots=True)
class DatagramBindingSpec(SerdeMixin):
    proto: str
    endpoint: str
    exchange: Exchange = "fire_and_forget"
    framing: FramingSpec = field(default_factory=BytesFramingSpec)
