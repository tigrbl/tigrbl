from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class DelimiterFramingSpec(RecordFramingSpec):
    delimiter: bytes = b"\n"

    def __post_init__(self):
        if not isinstance(self.delimiter, bytes) or not self.delimiter:
            raise ValueError("empty delimiter")
