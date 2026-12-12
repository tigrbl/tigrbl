"""Compatibility imports for the standalone multipart provider."""

from tigrbl_framing_multipart import (
    decode_multipart as _decode_multipart_form_data,
    encode_multipart as _encode_multipart_form_data,
)

__all__ = ["_decode_multipart_form_data", "_encode_multipart_form_data"]
