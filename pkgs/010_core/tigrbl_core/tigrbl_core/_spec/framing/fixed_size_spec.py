from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class FixedSizeFramingSpec(RecordFramingSpec):
    size: int

    def __post_init__(self):
        if type(self.size) is not int or self.size <= 0:
            raise ValueError("invalid record size")
