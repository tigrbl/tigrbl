from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType

from ..serde import SerdeMixin
from .codec_spec import CodecSpec

FIELD_FORMATS = MappingProxyType(
    dict(
        int8="b",
        uint8="B",
        int16="h",
        uint16="H",
        int32="i",
        uint32="I",
        int64="q",
        uint64="Q",
        float32="f",
        float64="d",
    )
)


@dataclass(frozen=True, slots=True)
class FixedLayoutFieldSpec(SerdeMixin):
    name: str
    dtype: str

    def __post_init__(self):
        if not self.name or self.dtype not in FIELD_FORMATS:
            raise ValueError("invalid fixed layout field")


@dataclass(frozen=True, slots=True)
class FixedLayoutCodecSpec(CodecSpec):
    kind: str = field(default="fixed", kw_only=True)
    fields: tuple[FixedLayoutFieldSpec, ...] = field(kw_only=True)
    byte_order: str = "big"

    def __post_init__(self):
        if self.kind != "fixed":
            raise ValueError("wrong codec discriminator")
        if (
            self.byte_order not in ("big", "little")
            or not self.fields
            or len({f.name for f in self.fields}) != len(self.fields)
        ):
            raise ValueError("expected explicit endian order and unique fields")

    @property
    def format(self):
        return (">" if self.byte_order == "big" else "<") + "".join(
            FIELD_FORMATS[f.dtype] for f in self.fields
        )
