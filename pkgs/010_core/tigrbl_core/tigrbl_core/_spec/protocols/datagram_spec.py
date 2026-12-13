from __future__ import annotations

from dataclasses import dataclass

from ..framing import DatagramFramingSpec, RecordSpec
from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class ProtocolDatagramSpec(SerdeMixin):
    name: str
    record: RecordSpec
    discriminator: bytes = b""

    def __post_init__(self):
        if not self.name or not isinstance(self.record.record_framing, DatagramFramingSpec):
            raise ValueError("expected named datagram record")
