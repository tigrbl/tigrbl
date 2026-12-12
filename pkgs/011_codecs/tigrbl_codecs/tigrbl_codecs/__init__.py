"""Link pure value codecs once, before accepting traffic."""

import json
from dataclasses import dataclass
from importlib import import_module
from typing import Any, Callable

from tigrbl_core._spec.serialization import CodecCapabilities, CodecSpec

from .legacy import _as_bytes


@dataclass(frozen=True, slots=True)
class Codec:
    capabilities: CodecCapabilities
    encode: Callable[[Any], bytes]
    decode: Callable[[bytes], Any]


def _invalid_number(value):
    raise ValueError(f"invalid JSON number {value}")


def link_codec(spec: CodecSpec, *, target: str = "python") -> Codec:
    if target != "python":
        raise ValueError(f"{spec.kind}: unsupported target {target}")
    caps = CodecCapabilities(
        spec.kind, spec.kind not in ("json", "text"), spec.kind in ("fixed", "protobuf")
    )
    if spec.kind == "json":
        return Codec(
            caps,
            lambda v: json.dumps(
                v,
                ensure_ascii=spec.ensure_ascii,
                allow_nan=False,
                separators=(",", ":") if spec.compact else None,
            ).encode(),
            lambda b: json.loads(b.decode("utf8"), parse_constant=_invalid_number),
        )
    if spec.kind == "text":
        import codecs

        enc = codecs.lookup(spec.encoding).name
        return Codec(caps, lambda v: v.encode(enc), lambda b: b.decode(enc))
    if spec.kind == "bytes":

        def raw(b):
            return _as_bytes(b, "bytes")

        return Codec(caps, raw, raw)
    if spec.kind not in ("msgpack", "cbor", "fixed", "protobuf"):
        raise ValueError(f"unknown codec {spec.kind}")
    try:
        provider = import_module("tigrbl_codec_" + spec.kind)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"{spec.kind}: install tigrbl-codec-{spec.kind} (missing {exc.name})"
        ) from exc
    return Codec(caps, *provider.link(spec))
