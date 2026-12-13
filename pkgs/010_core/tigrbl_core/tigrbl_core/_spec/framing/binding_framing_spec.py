"""Framing declarations for binding profiles and their string selectors."""

from __future__ import annotations


from .application.binding import ApplicationFramingSpec as ApplicationFramingSpec
from .application.binding import Framing as Framing
from .application.binding import FramingSpec as FramingSpec
from .application.binding import JsonFramingSpec as JsonFramingSpec
from .application.binding import JsonRpcFramingSpec as JsonRpcFramingSpec


from .application.binding import NdjsonFramingSpec as NdjsonFramingSpec
from .application.binding import SseFramingSpec as SseFramingSpec
from .application.binding import StreamFramingSpec as StreamFramingSpec
from .application.binding import TextFramingSpec as TextFramingSpec
from .application.binding import BytesFramingSpec as BytesFramingSpec
from .application.binding import BinaryFramingSpec as BinaryFramingSpec
from .application.binding import (
    MultipartFormDataFramingSpec as MultipartFormDataFramingSpec,
)
from .application.binding import MultipartMixedFramingSpec as MultipartMixedFramingSpec
from .application.binding import (
    MultipartRelatedFramingSpec as MultipartRelatedFramingSpec,
)
from .application.binding import (
    MultipartAlternativeFramingSpec as MultipartAlternativeFramingSpec,
)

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
