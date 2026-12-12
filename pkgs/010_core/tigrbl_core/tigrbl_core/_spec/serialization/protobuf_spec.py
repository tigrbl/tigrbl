from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class ProtobufCodecSpec(CodecSpec):
    kind: str = field(default="protobuf", kw_only=True)
    descriptor_set: bytes = field(kw_only=True)
    message: str = field(kw_only=True)

    def __post_init__(self):
        if self.kind != "protobuf":
            raise ValueError("wrong codec discriminator")
        if not self.message or not self.descriptor_set:
            raise ValueError("protobuf requires a descriptor set and message name")
