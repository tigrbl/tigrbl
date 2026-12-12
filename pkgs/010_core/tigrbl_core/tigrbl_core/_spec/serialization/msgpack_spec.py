from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class MessagePackCodecSpec(CodecSpec):
    kind: str = field(default="msgpack", kw_only=True)
    use_bin_type: bool = True

    def __post_init__(self):
        if self.kind != "msgpack":
            raise ValueError("wrong codec discriminator")
