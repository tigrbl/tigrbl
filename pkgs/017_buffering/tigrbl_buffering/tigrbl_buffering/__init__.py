"""Buffer providers. Each link creates an independent storage factory."""

from types import MappingProxyType
import tigrbl_buffer_ring
import tigrbl_buffer_fifo
from tigrbl_buffer_base import BufferCapabilities, Cursor, Entry
from tigrbl_buffer_ring import RingBuffer
from tigrbl_buffer_fifo import BoundedFIFO

PROVIDERS = MappingProxyType({"ring": tigrbl_buffer_ring, "fifo": tigrbl_buffer_fifo})
__all__ = [
    "BufferCapabilities",
    "Cursor",
    "Entry",
    "RingBuffer",
    "BoundedFIFO",
    "PROVIDERS",
    "link_buffer",
]


def link_buffer(spec):
    if spec is None:
        return lambda: None
    try:
        provider = PROVIDERS[spec.kind]
    except KeyError as exc:
        raise ValueError(f"unknown buffer {spec.kind}") from exc
    return provider.link(spec)
