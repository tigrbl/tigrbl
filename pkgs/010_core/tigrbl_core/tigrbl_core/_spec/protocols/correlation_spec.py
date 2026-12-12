from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class CorrelationSpec(SerdeMixin):
    request_field: str = "id"
    response_field: str = "id"
