from __future__ import annotations

from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class CodecSpec(SerdeMixin):
    """Wire representation. Implementations are resolved only when linking."""

    kind: str

    def __post_init__(self):
        if not self.kind:
            raise ValueError("codec kind is required")


@dataclass(frozen=True, slots=True)
class CodecCapabilities(SerdeMixin):
    kind: str
    binary: bool
    schema_required: bool = False
    supports_encode: bool = True
    supports_decode: bool = True
    targets: tuple[str, ...] = ("python",)
