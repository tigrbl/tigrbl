from __future__ import annotations

from dataclasses import dataclass

from .record_framing_spec import RecordFramingSpec


@dataclass(frozen=True, slots=True)
class WholeMessageFramingSpec(RecordFramingSpec):
    pass
