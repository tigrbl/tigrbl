"""Framing declarations for binding profiles and their string selectors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..serde import SerdeMixin

Framing = Literal[
    "json",
    "jsonrpc",
    "ndjson",
    "sse",
    "stream",
    "text",
    "binary",
    "bytes",
    "multipart/form-data",
    "multipart/mixed",
    "multipart/related",
    "multipart/alternative",
]


@dataclass(frozen=True, slots=True)
class FramingSpec(SerdeMixin):
    kind: Framing
    required_subprotocol: str | None = None

    def __str__(self) -> str:
        return self.kind


@dataclass(frozen=True, slots=True)
class JsonFramingSpec(FramingSpec):
    kind: Literal["json"] = "json"


@dataclass(frozen=True, slots=True)
class ApplicationFramingSpec(FramingSpec):
    """Envelope applied to deserialized values."""


@dataclass(frozen=True, slots=True)
class JsonRpcFramingSpec(ApplicationFramingSpec):
    kind: Literal["jsonrpc"] = "jsonrpc"
    required_subprotocol: str | None = "jsonrpc"

    def record(
        self, boundary=None, *, max_record_bytes=3 * 1024 * 1024, ensure_ascii=False
    ):
        """Compose the application envelope with a JSON carrier and record boundary."""
        from ..serialization import JsonCodecSpec
        from .record_spec import RecordSpec
        from .whole_message_spec import WholeMessageFramingSpec

        return RecordSpec(
            JsonCodecSpec(ensure_ascii=ensure_ascii),
            WholeMessageFramingSpec() if boundary is None else boundary,
            max_record_bytes=max_record_bytes,
            application_frame=self,
        )


@dataclass(frozen=True, slots=True)
class NdjsonFramingSpec(FramingSpec):
    kind: Literal["ndjson"] = "ndjson"
    required_subprotocol: str | None = "ndjson"


@dataclass(frozen=True, slots=True)
class SseFramingSpec(FramingSpec):
    kind: Literal["sse"] = "sse"


@dataclass(frozen=True, slots=True)
class StreamFramingSpec(FramingSpec):
    kind: Literal["stream"] = "stream"


@dataclass(frozen=True, slots=True)
class TextFramingSpec(FramingSpec):
    kind: Literal["text"] = "text"


@dataclass(frozen=True, slots=True)
class BytesFramingSpec(FramingSpec):
    kind: Literal["bytes"] = "bytes"


@dataclass(frozen=True, slots=True)
class BinaryFramingSpec(FramingSpec):
    kind: Literal["binary"] = "binary"


@dataclass(frozen=True, slots=True)
class MultipartFormDataFramingSpec(FramingSpec):
    kind: Literal["multipart/form-data"] = "multipart/form-data"


@dataclass(frozen=True, slots=True)
class MultipartMixedFramingSpec(FramingSpec):
    kind: Literal["multipart/mixed"] = "multipart/mixed"


@dataclass(frozen=True, slots=True)
class MultipartRelatedFramingSpec(FramingSpec):
    kind: Literal["multipart/related"] = "multipart/related"


@dataclass(frozen=True, slots=True)
class MultipartAlternativeFramingSpec(FramingSpec):
    kind: Literal["multipart/alternative"] = "multipart/alternative"


MULTIPART_SPEC_BY_KIND: dict[str, type[FramingSpec]] = {
    "multipart/form-data": MultipartFormDataFramingSpec,
    "multipart/mixed": MultipartMixedFramingSpec,
    "multipart/related": MultipartRelatedFramingSpec,
    "multipart/alternative": MultipartAlternativeFramingSpec,
}

FRAMING_SPEC_BY_KIND: dict[str, type[FramingSpec]] = {
    "json": JsonFramingSpec,
    "jsonrpc": JsonRpcFramingSpec,
    "ndjson": NdjsonFramingSpec,
    "sse": SseFramingSpec,
    "stream": StreamFramingSpec,
    "text": TextFramingSpec,
    "bytes": BytesFramingSpec,
    "binary": BinaryFramingSpec,
    **MULTIPART_SPEC_BY_KIND,
}


def normalize_framing_spec(
    framing: FramingSpec | None,
    *,
    default: FramingSpec | None = None,
) -> FramingSpec:
    if framing is None and default is not None:
        return default
    if type(framing) is FramingSpec:
        raise TypeError("framing must be a concrete FramingSpec subclass")
    if isinstance(framing, FramingSpec):
        return framing
    raise TypeError("framing must be a FramingSpec")


def framing_spec_from_kind(framing: FramingSpec | str | None) -> FramingSpec | None:
    if framing is None or isinstance(framing, FramingSpec):
        return framing
    if not isinstance(framing, str):
        raise TypeError("framing kind must be a string or FramingSpec")
    try:
        spec_type = FRAMING_SPEC_BY_KIND[framing]
    except KeyError as exc:
        raise ValueError(f"unsupported framing kind {framing!r}") from exc
    return spec_type()


def framing_spec_name(framing: FramingSpec | None) -> str:
    if isinstance(framing, FramingSpec):
        return framing.__class__.__name__
    return ""


def framing_kind(framing: FramingSpec | None) -> str:
    if framing is None:
        return ""
    if isinstance(framing, FramingSpec):
        return framing.kind
    raise TypeError("framing must be a FramingSpec")
