"""Built-in declarations mapped to their standalone providers."""

from types import MappingProxyType
from tigrbl_core._spec import framing

import tigrbl_framing_app_frame as app_frame
import tigrbl_framing_datagram as datagram
import tigrbl_framing_whole_message as whole_message
import tigrbl_framing_stream as stream
import tigrbl_framing_length_prefixed as length_prefixed
import tigrbl_framing_fixed_size as fixed_size
import tigrbl_framing_delimiter as delimiter
import tigrbl_framing_varint_length as varint_length
import tigrbl_framing_multipart as multipart
import tigrbl_framing_jsonrpc as jsonrpc
import tigrbl_framing_ndjson as ndjson
import tigrbl_framing_sse as sse

PROVIDERS = MappingProxyType(
    {
        framing.AppFrameFramingSpec: app_frame,
        framing.DatagramFramingSpec: datagram,
        framing.WholeMessageFramingSpec: whole_message,
        framing.StreamRecordFramingSpec: stream,
        framing.LengthPrefixedFramingSpec: length_prefixed,
        framing.FixedSizeFramingSpec: fixed_size,
        framing.DelimiterFramingSpec: delimiter,
        framing.VarintLengthFramingSpec: varint_length,
        framing.MultipartFramingSpec: multipart,
        **{cls: multipart for cls in framing.MULTIPART_SPEC_BY_KIND.values()},
        framing.JsonRpcFramingSpec: jsonrpc,
        framing.NdjsonFramingSpec: ndjson,
        framing.SseFramingSpec: sse,
    }
)


def provider_for(spec):
    for cls in type(spec).__mro__:
        if cls in PROVIDERS:
            return PROVIDERS[cls]
    raise ValueError(f"unsupported framing spec: {type(spec).__name__}")
