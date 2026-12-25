"""Link pure value codecs once, before accepting traffic."""

from dataclasses import dataclass
from importlib import import_module
from typing import Any, Callable

from .stream import stream_capabilities as stream_capabilities
from .stream import StreamCodec as StreamCodec, link_stream_codec as link_stream_codec
from tigrbl_core._spec.serialization import CodecCapabilities, CodecSpec


@dataclass(frozen=True, slots=True)
class Codec:
    capabilities: CodecCapabilities
    encode: Callable[[Any], bytes]
    decode: Callable[[bytes], Any]


def link_codec(spec: CodecSpec, *, target: str = "python") -> Codec:
    if target != "python":
        raise ValueError(f"{spec.kind}: unsupported target {target}")
    if spec.kind == "jsonrpc":
        raise ValueError(
            "The JSON-RPC codec was retired before publication. "
            "Use tigrbl_framing.link_record(JsonRpcFramingSpec().record())."
        )
    caps = CodecCapabilities(
        spec.kind, spec.kind not in ("json", "text"), spec.kind in ("fixed", "protobuf")
    )
    if spec.kind not in (
        "json",
        "text",
        "bytes",
        "msgpack",
        "cbor",
        "fixed",
        "protobuf",
    ):
        raise ValueError(f"unknown codec {spec.kind}")
    name = spec.kind
    if name == "json" and getattr(spec, "provider", "json") == "orjson":
        name = "orjson"
    try:
        provider = import_module("tigrbl_codec_" + name)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"{spec.kind}: install tigrbl-codec-{name} (missing {exc.name})"
        ) from exc
    return Codec(caps, *provider.link(spec))
