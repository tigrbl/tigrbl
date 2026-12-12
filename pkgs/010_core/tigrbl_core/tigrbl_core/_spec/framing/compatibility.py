"""Deprecated import path for binding framing declarations."""

from warnings import warn as _warn

from . import (
    BinaryFramingSpec as BinaryFramingSpec,
    BytesFramingSpec as BytesFramingSpec,
    FRAMING_SPEC_BY_KIND as FRAMING_SPEC_BY_KIND,
    Framing as Framing,
    FramingSpec as FramingSpec,
    JsonFramingSpec as JsonFramingSpec,
    JsonRpcFramingSpec as JsonRpcFramingSpec,
    MultipartAlternativeFramingSpec as MultipartAlternativeFramingSpec,
    MultipartFormDataFramingSpec as MultipartFormDataFramingSpec,
    MultipartFramingSpec as MultipartFramingSpec,
    MultipartLimitsSpec as MultipartLimitsSpec,
    MultipartMixedFramingSpec as MultipartMixedFramingSpec,
    MultipartPartSpec as MultipartPartSpec,
    MultipartRelatedFramingSpec as MultipartRelatedFramingSpec,
    NdjsonFramingSpec as NdjsonFramingSpec,
    SseFramingSpec as SseFramingSpec,
    StreamFramingSpec as StreamFramingSpec,
    TextFramingSpec as TextFramingSpec,
    framing_kind as framing_kind,
    framing_spec_from_kind as framing_spec_from_kind,
    framing_spec_name as framing_spec_name,
    normalize_framing_spec as normalize_framing_spec,
)

_warn(
    "tigrbl_core._spec.framing.compatibility is deprecated. "
    "Import the same name from tigrbl_core._spec.framing instead. "
    "For example, use from tigrbl_core._spec.framing import JsonRpcFramingSpec. "
    "For configurable multipart records use "
    "from tigrbl import MultipartFramingSpec, MultipartPartSpec, MultipartLimitsSpec.",
    DeprecationWarning,
    stacklevel=2,
)
