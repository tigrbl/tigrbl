from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class JsonCodecSpec(CodecSpec):
    kind: str = field(default="json", kw_only=True)
    ensure_ascii: bool = False
    compact: bool = True

    def __post_init__(self):
        if self.kind != "json":
            raise ValueError("wrong codec discriminator")
