from dataclasses import dataclass
from typing import Callable, ClassVar, Literal


@dataclass(frozen=True, slots=True)
class ApplicationFrameCapabilities:
    """An envelope wraps values. Containers and binary frames have their own wire format."""

    kind: str
    representation: Literal["value", "binary", "container", "sequence"] = "value"
    incremental: bool = False
    supports_decode: bool = True
    supports_encode: bool = True
    supports_batch: bool = False
    supports_nesting: bool = False
    supported_codecs: tuple[str, ...] = ()
    structured: ClassVar[bool] = True


@dataclass(frozen=True, slots=True)
class StructuredFraming:
    capabilities: ApplicationFrameCapabilities
    encode: Callable
    decode: Callable | None
    new_decoder: Callable | None = None
