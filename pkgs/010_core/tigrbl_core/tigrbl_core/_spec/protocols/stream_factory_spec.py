from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .stream_spec import ProtocolStreamSpec


@dataclass(frozen=True, slots=True)
class StreamFactorySpec(SerdeMixin):
    stream: ProtocolStreamSpec
    initiator: str
    creation: str
    max_concurrent: int = 1
    close_on: str | None = None
    open_timeout_ms: int = 10000

    def __post_init__(self):
        if (
            self.initiator not in ("client", "server")
            or self.max_concurrent <= 0
            or self.open_timeout_ms <= 0
        ):
            raise ValueError("invalid stream factory limits or initiator")
        if self.creation not in (
            "on_connect",
            "on_demand",
            "per_request",
            "per_invocation",
            "per_subscription",
            "per_topic",
            "per_track",
            "per_transfer",
            "pooled",
        ):
            raise ValueError("unknown stream trigger")
        if self.stream.identification == "first_bidi" and (
            self.creation != "on_connect" or self.max_concurrent != 1
        ):
            raise ValueError("first bidi requires a singleton on connect")
