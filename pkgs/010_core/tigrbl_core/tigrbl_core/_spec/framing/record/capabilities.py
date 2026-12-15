from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True, slots=True)
class RecordFramingCapabilities:
    """Byte boundary properties available at link time."""

    kind: str
    incremental: bool = False
    carrier_unit: bool = False
    supports_decode: bool = True
    supports_size_limit: bool = True
    # Opt in only when read_message, frame and abort share no per-message state.
    stateless_messages: bool = False
    structured: ClassVar[bool] = False

    @property
    def supports_fragmentation(self):
        return self.incremental

    @property
    def supports_coalescing(self):
        return self.incremental

    @property
    def supports_remainder(self):
        return self.incremental

    @property
    def requires_carrier_boundary(self):
        return self.carrier_unit
