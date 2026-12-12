from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin
from .datagram_spec import ProtocolDatagramSpec
from .stream_factory_spec import StreamFactorySpec


@dataclass(frozen=True, slots=True)
class ProtocolSessionSpec(SerdeMixin):
    streams: tuple[StreamFactorySpec, ...] = ()
    datagrams: tuple[ProtocolDatagramSpec, ...] = ()

    def __post_init__(self):
        roles = [s.stream.name for s in self.streams] + [d.name for d in self.datagrams]
        if len(set(roles)) != len(roles):
            raise ValueError("duplicate role")
        if sum(s.stream.identification == "first_bidi" for s in self.streams) > 1:
            raise ValueError("ambiguous first stream")
        for i, d in enumerate(self.datagrams):
            for other in self.datagrams[i + 1 :]:
                if d.discriminator.startswith(
                    other.discriminator
                ) or other.discriminator.startswith(d.discriminator):
                    raise ValueError("ambiguous datagram prefix")
