"""Public linker and compatibility exports for record framing."""

from tigrbl_framing_base import (
    ByteFramer,
    FramingCapabilities,
    FramingPlan,
    StructuredFraming,
)
from tigrbl_framing_multipart import MultipartLimitError
from tigrbl_framing_multipart import decode_multipart, encode_multipart, decode_form
from tigrbl_framing_ndjson import decode_ndjson, encode_ndjson
from tigrbl_framing_sse import encode_sse, encode_sse_event
from .linker import Framer, link_byte_framing, link_framing
from .registry import PROVIDERS, provider_for

from tigrbl_core._spec.framing import (
    ApplicationFrameCapabilities,
    RecordFramingCapabilities,
)
from .registry import (
    FramingRegistry,
    RECORD_PROVIDERS,
    APPLICATION_PROVIDERS,
    register_application_framing,
    register_record_framing,
    discover_framing,
)
from .linker import link_application_framing, link_record_framing
from .composition import RecordPlan, RecordReader, link_record
from .presets import ndjson_record

__all__ = [
    "ApplicationFrameCapabilities",
    "RecordFramingCapabilities",
    "FramingRegistry",
    "RECORD_PROVIDERS",
    "APPLICATION_PROVIDERS",
    "register_application_framing",
    "register_record_framing",
    "discover_framing",
    "link_application_framing",
    "link_record_framing",
    "RecordPlan",
    "RecordReader",
    "link_record",
    "ndjson_record",
    "ByteFramer",
    "Framer",
    "FramingCapabilities",
    "FramingPlan",
    "StructuredFraming",
    "PROVIDERS",
    "provider_for",
    "link_byte_framing",
    "link_framing",
    "MultipartLimitError",
    "decode_form",
    "encode_sse_event",
    "encode_multipart",
    "decode_multipart",
    "encode_ndjson",
    "decode_ndjson",
    "encode_sse",
]
