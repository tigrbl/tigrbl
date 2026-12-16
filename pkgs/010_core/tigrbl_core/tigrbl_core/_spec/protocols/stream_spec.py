from __future__ import annotations

from dataclasses import dataclass

from ..framing import DatagramFramingSpec, RecordSpec
from ..pipelines import StreamPipelineSpec
from ..serde import SerdeMixin
from .message_spec import ProtocolMessageSpec


@dataclass(frozen=True, slots=True)
class ProtocolStreamSpec(SerdeMixin):
    name: str
    direction: str
    record: RecordSpec
    identification: str = "preamble"
    messages: tuple[ProtocolMessageSpec, ...] = ()
    pipeline: StreamPipelineSpec | None = None

    def __post_init__(self):
        if not self.name or self.direction not in ("unidirectional", "bidirectional"):
            raise ValueError("invalid stream role")
        if self.identification not in ("preamble", "announcement", "first_bidi"):
            raise ValueError("invalid role identification")
        if self.identification == "first_bidi" and self.direction != "bidirectional":
            raise ValueError("expected bidi stream")
        if isinstance(self.record.record_framing, DatagramFramingSpec):
            raise ValueError("datagram on stream")
