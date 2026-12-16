"""Bounded matroska provider."""

from tigrbl_container_base import ContainerCapabilities, link_native

KIND = "matroska"
CAPABILITIES = ContainerCapabilities(KIND, True, True, False)


def link(spec):
    return link_native(spec)
