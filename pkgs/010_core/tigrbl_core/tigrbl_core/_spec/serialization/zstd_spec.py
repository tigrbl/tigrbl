from dataclasses import dataclass, field
from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class ZstdCodecSpec(CodecSpec):
    """One bounded Zstandard frame per flush or full block."""

    kind: str = field(default="zstd", kw_only=True)
    block_bytes: int = 65536

    def __post_init__(self):
        if self.kind != "zstd" or not 0 < self.block_bytes <= 16 * 1024 * 1024:
            raise ValueError("invalid Zstandard block size")
