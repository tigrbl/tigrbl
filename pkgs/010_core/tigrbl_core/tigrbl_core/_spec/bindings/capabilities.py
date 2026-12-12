from dataclasses import dataclass

from ..serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class BindingCapabilities(SerdeMixin):
    """Explicit capabilities for the attached server, never inferred from a URL."""

    carriers: tuple[str, ...]
    streams: tuple[str, ...] = ()
    datagram_bytes: int = 0
    negotiation: bool = False
    target: str = "python"
