from __future__ import annotations

from dataclasses import dataclass, field

from .codec_spec import CodecSpec


@dataclass(frozen=True, slots=True)
class JsonCodecSpec(CodecSpec):
    kind: str = field(default="json", kw_only=True)
    ensure_ascii: bool = False
    compact: bool = True
    provider: str = field(default="json", kw_only=True)

    def __post_init__(self):
        if self.provider not in ("json", "orjson"):
            raise ValueError("unsupported JSON provider")
        if self.kind != "json":
            raise ValueError("wrong codec discriminator")


@dataclass(frozen=True, slots=True)
class JsonRpcCodecSpec(JsonCodecSpec):
    """JSON-RPC 2.0 envelope validation over UTF-8 JSON."""
    kind: str = field(default="jsonrpc", kw_only=True)

    def __post_init__(self):
        import warnings

        warnings.warn(
            "JsonRpcCodecSpec is deprecated. Use JsonRpcFramingSpec().record() "
            "with JsonCodecSpec for serialization.",
            DeprecationWarning,
            stacklevel=3,
        )
        if self.kind != "jsonrpc":
            raise ValueError("wrong codec discriminator")
