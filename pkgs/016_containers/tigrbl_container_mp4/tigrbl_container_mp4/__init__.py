"""Bounded mp4 provider."""

from tigrbl_container_base import ContainerCapabilities, link_native

KIND = "mp4"
CAPABILITIES = ContainerCapabilities(KIND, True, True, False)


def link(spec):
    return link_native(spec)
