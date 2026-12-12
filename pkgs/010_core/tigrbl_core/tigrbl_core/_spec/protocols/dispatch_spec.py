from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class DispatchSpec(SerdeMixin):
    discriminator: str
    operations: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if len(dict(self.operations)) != len(self.operations):
            raise ValueError("duplicate message discriminator")
