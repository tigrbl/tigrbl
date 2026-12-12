from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class CborCodecSpec(CodecSpec):
    kind: str = field(default="cbor", kw_only=True)
    canonical: bool = True

    def __post_init__(self):
        if self.kind != "cbor":
            raise ValueError("wrong codec discriminator")
