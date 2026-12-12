from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .protocol_spec import ApplicationProtocolSpec


@dataclass(frozen=True, slots=True)
class SubprotocolSpec(SerdeMixin):
    token: str
    protocol: ApplicationProtocolSpec

    def __post_init__(self):
        if not isinstance(self.protocol, ApplicationProtocolSpec):
            raise TypeError("expected application protocol")
        if not self.token or not self.token.isascii() or not self.token.isprintable():
            raise ValueError("invalid wire token")
