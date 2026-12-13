from __future__ import annotations

from dataclasses import dataclass

from ...serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class RecordFramingSpec(SerdeMixin):
    """Boundary rule for a single direction."""

    pass
