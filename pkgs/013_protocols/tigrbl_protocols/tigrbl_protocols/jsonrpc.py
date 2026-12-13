"""Compatibility names for the standalone JSON-RPC envelope provider."""
from tigrbl_framing_jsonrpc import (
    prepare_jsonrpc as _prepare_jsonrpc_payload,
    validate_jsonrpc as _validate_jsonrpc_payload,
)
__all__ = ["_prepare_jsonrpc_payload", "_validate_jsonrpc_payload"]
