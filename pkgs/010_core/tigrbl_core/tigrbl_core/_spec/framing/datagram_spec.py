from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class DatagramFramingSpec(RecordFramingSpec):
    max_record_bytes: int = 1200

    def __post_init__(self):
        if self.max_record_bytes <= 0:
            raise ValueError("invalid datagram size")
