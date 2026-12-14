from dataclasses import dataclass
from typing import Any, Callable, ClassVar, Iterable, Literal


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
class InvocationFraming:
    """Value-frame semantics. Providers never resolve targets or execute operations."""

    selector: Callable[[Any], str | None]
    payload: Callable[[Any], Any]
    correlation: Callable[[Any], Any]
    expects_reply: Callable[[Any], bool]
    batch: Callable[[Any], Iterable[Any] | None]
    result: Callable[[Any, Any], Any]
    error: Callable[[Any, Any], Any]
    failure: Callable[..., Any]
    # Opt in only when correlation is exactly value.get(key) for plain dicts.
    correlation_key: str | None = None


@dataclass(frozen=True, slots=True)
class StructuredFraming:
    capabilities: ApplicationFrameCapabilities
    encode: Callable
    decode: Callable | None
    new_decoder: Callable | None = None
    invocation: InvocationFraming | None = None
