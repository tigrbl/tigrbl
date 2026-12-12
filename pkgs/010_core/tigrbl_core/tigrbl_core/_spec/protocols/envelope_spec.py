from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class EnvelopeSpec(SerdeMixin):
    discriminator: str
    payload_field: str
