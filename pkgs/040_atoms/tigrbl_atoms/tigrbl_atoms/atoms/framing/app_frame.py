"""Compatibility imports for the standalone versioned frame provider."""

from tigrbl_framing.app_frame import (
    DEFAULT_MAX_PAYLOAD_SIZE,
    HEADER_SIZE,
    RESERVED_FLAG_MASK,
    SUPPORTED_VERSION,
    FrameStreamDecoder,
    decode_app_frame,
    decode_app_frames,
    encode_app_frame,
)

__all__ = [
    "DEFAULT_MAX_PAYLOAD_SIZE",
    "HEADER_SIZE",
    "RESERVED_FLAG_MASK",
    "SUPPORTED_VERSION",
    "FrameStreamDecoder",
    "decode_app_frame",
    "decode_app_frames",
    "encode_app_frame",
]
