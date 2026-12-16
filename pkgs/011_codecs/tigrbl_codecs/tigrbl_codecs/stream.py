"""Link installed stream codecs once per plan."""

from importlib import import_module
from types import MappingProxyType
from tigrbl_codec_base import StreamCodec, Transform

PROVIDERS = MappingProxyType(
    {
        name: "tigrbl_codec_" + name
        for name in (
            "text",
            "base64",
            "gzip",
            "zstd",
            "pcm",
            "opus",
            "aac",
            "mp3",
            "flac",
            "vorbis",
            "vp8",
            "vp9",
            "h264",
            "h265",
            "av1",
            "mjpeg",
        )
    }
)


def link_stream_codec(spec, *, target="python", providers=None):
    from . import link_codec

    if providers and spec.kind in providers:
        return providers[spec.kind](spec, target=target)
    if target != "python":
        raise ValueError("unsupported stream target")
    if spec.kind in PROVIDERS:
        try:
            return import_module(PROVIDERS[spec.kind]).link_stream(spec)
        except ImportError as exc:
            raise ValueError(
                f"{spec.kind}: missing codec dependency {exc.name}"
            ) from exc
    codec = link_codec(spec, target=target)
    return StreamCodec(
        lambda: Transform(lambda v: (codec.encode(v),)),
        lambda: Transform(lambda b: (codec.decode(b),)),
        input_type="bytes" if spec.kind == "bytes" else "value",
        preserves_boundaries=True,
    )


def stream_capabilities(spec, *, target="python", providers=None):
    """Resolve the installed configuration before advertising its operations."""
    from tigrbl_core._spec.serialization import CodecCapabilities

    linked = link_stream_codec(spec, target=target, providers=providers)
    return CodecCapabilities(
        kind=spec.kind,
        binary=True,
        targets=(target,),
        stateful=spec.kind in PROVIDERS,
        incremental=spec.kind in PROVIDERS,
        supports_flush=spec.kind in ("zstd", "gzip"),
        input_type=linked.input_type,
        output_type=linked.output_type,
    )
