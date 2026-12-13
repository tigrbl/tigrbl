"""Archived import path for pre-release source users."""
import warnings

from tigrbl_framing_jsonrpc import (
    error_response,
    prepare_jsonrpc,
    result_response,
    validate_jsonrpc,
)

__all__ = ["prepare_jsonrpc", "validate_jsonrpc", "error_response", "result_response"]

warnings.warn(
    "tigrbl_protocol_jsonrpc was retired before publication. "
    "Import JSON-RPC envelope helpers from tigrbl_framing_jsonrpc.",
    DeprecationWarning,
    stacklevel=2,
)
