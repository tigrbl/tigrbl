from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class TextCodecSpec(CodecSpec):
    kind: str = field(default="text", kw_only=True)
    encoding: str = "utf-8"

    def __post_init__(self):
        if self.kind != "text":
            raise ValueError("wrong codec discriminator")
