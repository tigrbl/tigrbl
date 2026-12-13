from __future__ import annotations

from .app_frame import (
    DEFAULT_MAX_PAYLOAD_SIZE,
    HEADER_SIZE,
    RESERVED_FLAG_MASK,
    SUPPORTED_VERSION,
    FrameStreamDecoder,
    decode_app_frame,
    decode_app_frames,
    encode_app_frame,
)
from .codec import (
    FRAME_CODECS,
    FrameCodec,
    decode_frame,
    decode_webtransport_inner_frame,
    encode_frame,
    encode_webtransport_inner_frame,
    get_frame_codec,
    supported_frame_codecs,
)
from .jsonrpc_records import (
    DEFAULT_MAX_RECORD_BYTES,
    JsonRpcRecordDecoder,
    decode_jsonrpc_records,
    encode_jsonrpc_record,
)

WebTransportRecordDecoder = JsonRpcRecordDecoder

__all__ = [
    "JsonRpcRecordDecoder",
    "DEFAULT_MAX_PAYLOAD_SIZE",
    "DEFAULT_MAX_RECORD_BYTES",
    "FRAME_CODECS",
    "HEADER_SIZE",
    "RESERVED_FLAG_MASK",
    "SUPPORTED_VERSION",
    "FrameCodec",
    "FrameStreamDecoder",
    "WebTransportRecordDecoder",
    "decode_app_frame",
    "decode_app_frames",
    "decode_frame",
    "decode_jsonrpc_records",
    "decode_webtransport_inner_frame",
    "encode_app_frame",
    "encode_frame",
    "encode_jsonrpc_record",
    "encode_webtransport_inner_frame",
    "get_frame_codec",
    "supported_frame_codecs",
]
