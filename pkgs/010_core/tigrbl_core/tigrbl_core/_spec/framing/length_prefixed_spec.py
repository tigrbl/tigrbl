from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class LengthPrefixedFramingSpec(RecordFramingSpec):
    width: int = 4
    byte_order: str = "big"
    max_record_bytes: int = 3 * 1024 * 1024

    def __post_init__(self):
        if (
            self.width not in (1, 2, 4, 8)
            or self.byte_order not in ("big", "little")
            or self.max_record_bytes <= 0
        ):
            raise ValueError("invalid length prefix")
