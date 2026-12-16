"""Stateful mjpeg provider using the optional native backend."""

from tigrbl_codec_base import link_native

KIND = "mjpeg"


def link_stream(spec):
    if spec.kind != KIND:
        raise ValueError("wrong codec")
    return link_native(spec, "mjpeg")
