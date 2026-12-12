from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class BytesCodecSpec(CodecSpec):
    kind: str = field(default="bytes", kw_only=True)

    def __post_init__(self):
        if self.kind != "bytes":
            raise ValueError("wrong codec discriminator")
