"""Carrier-independent protocol helpers."""

from .jsonrpc import _prepare_jsonrpc_payload as prepare_jsonrpc
from .jsonrpc import _validate_jsonrpc_payload as validate_jsonrpc

__all__ = ["prepare_jsonrpc", "validate_jsonrpc"]
