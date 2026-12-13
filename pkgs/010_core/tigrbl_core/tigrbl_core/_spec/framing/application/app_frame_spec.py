from dataclasses import dataclass

from ...serde import SerdeMixin


@dataclass(frozen=True, slots=True)
class AppFrameFramingSpec(SerdeMixin):
    """Versioned application frames with a kind, flags and a binary payload."""

    max_payload_size: int = 16 * 1024 * 1024

    def __post_init__(self):
        if (
            type(self.max_payload_size) is not int
            or not 0 < self.max_payload_size <= 0xFFFFFFFF
        ):
            raise ValueError("invalid app frame payload limit")
