from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class VarintLengthFramingSpec(RecordFramingSpec):
    dialect: str = "uleb128"

    def __post_init__(self):
        if self.dialect not in ("uleb128", "quic"):
            raise ValueError("unsupported varint dialect")
