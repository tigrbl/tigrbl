from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class MultipartFramingSpec(RecordFramingSpec):
    boundary: str

    def __post_init__(self):
        if (
            not 1 <= len(self.boundary) <= 70
            or not self.boundary.isprintable()
            or not self.boundary.isascii()
        ):
            raise ValueError("invalid multipart boundary")
