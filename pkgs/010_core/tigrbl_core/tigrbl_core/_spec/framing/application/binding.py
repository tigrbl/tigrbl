"""Framing declarations for binding profiles and their string selectors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ...serde import SerdeMixin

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
        self, boundary=None, *, max_record_bytes=3 * 1024 * 1024, ensure_ascii=False, provider="json"
    ):
        """Compose the application envelope with a JSON carrier and record boundary."""
        from ...serialization import JsonCodecSpec
        from ..record_spec import RecordSpec
        from ..record.whole_message_spec import WholeMessageFramingSpec

        return RecordSpec(
            JsonCodecSpec(ensure_ascii=ensure_ascii, provider=provider),
            record_framing=WholeMessageFramingSpec() if boundary is None else boundary,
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
