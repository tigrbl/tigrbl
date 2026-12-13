"""Link pure value codecs once, before accepting traffic."""

from dataclasses import dataclass
from importlib import import_module
from typing import Any, Callable

from tigrbl_core._spec.serialization import CodecCapabilities, CodecSpec




@dataclass(frozen=True, slots=True)
class Codec:
    capabilities: CodecCapabilities
    encode: Callable[[Any], bytes]
    decode: Callable[[bytes], Any]


def link_codec(spec: CodecSpec, *, target: str = "python") -> Codec:
    if target != "python":
        raise ValueError(f"{spec.kind}: unsupported target {target}")
    caps = CodecCapabilities(
        spec.kind, spec.kind not in ("json", "jsonrpc", "text"), spec.kind in ("fixed", "protobuf")
    )
    if spec.kind not in ("json", "jsonrpc", "text", "bytes", "msgpack", "cbor", "fixed", "protobuf"):
        raise ValueError(f"unknown codec {spec.kind}")
    try:
        provider = import_module("tigrbl_codec_" + spec.kind)
    except ModuleNotFoundError as exc:
        if spec.kind == "jsonrpc":
            raise ValueError(
                "The JSON-RPC codec was retired before publication. "
                "Use tigrbl_framing.link_record(JsonRpcFramingSpec().record())."
            ) from exc
        raise ValueError(
            f"{spec.kind}: install tigrbl-codec-{spec.kind} (missing {exc.name})"
        ) from exc
    return Codec(caps, *provider.link(spec))
