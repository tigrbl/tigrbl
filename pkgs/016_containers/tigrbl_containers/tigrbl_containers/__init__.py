"""Registry of container providers."""

from importlib import import_module
from types import MappingProxyType

from tigrbl_container_webm import WEBM_CLUSTER, WEBM_HEADER, WebMParts, webm_checkpoint
from tigrbl_container_zip import ZipEntries

__all__ = [
    "PROVIDERS",
    "WEBM_CLUSTER",
    "WEBM_HEADER",
    "WebMParts",
    "ZipEntries",
    "link_container",
    "webm_checkpoint",
]
PROVIDERS = MappingProxyType(
    {
        name: "tigrbl_container_" + name
        for name in [
            "webm",
            "matroska",
            "mp4",
            "mpegts",
            "ogg",
            "wav",
            "zip",
            "tar",
            "parquet",
        ]
    }
)


def link_container(spec):
    try:
        return import_module(PROVIDERS[spec.kind]).link(spec)
    except KeyError as exc:
        raise ValueError(f"unknown container {spec.kind}") from exc
    except ImportError as exc:
        raise ValueError(f"{spec.kind}: missing dependency {exc.name}") from exc
