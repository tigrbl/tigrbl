from __future__ import annotations

from dataclasses import dataclass

from ..framing import RecordSpec
from ..serde import SerdeMixin
from .correlation_spec import CorrelationSpec
from .dispatch_spec import DispatchSpec
from .envelope_spec import EnvelopeSpec
from .protocol_session_spec import ProtocolSessionSpec


@dataclass(frozen=True, slots=True)
class ApplicationProtocolSpec(SerdeMixin):
    name: str
    version: str
    session: ProtocolSessionSpec | None = None
    record: RecordSpec | None = None
    envelope: EnvelopeSpec | None = None
    dispatch: DispatchSpec | None = None
    correlation: CorrelationSpec | None = None

    def __post_init__(self):
        if not self.name or not self.version:
            raise ValueError("protocol identity required")
        if self.session and self.record:
            raise ValueError("place session records on their lanes")
