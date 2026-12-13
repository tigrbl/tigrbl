"""Carrier-independent JSON-RPC response semantics."""

from typing import Any
from tigrbl_framing_jsonrpc import (
    prepare_jsonrpc as prepare_jsonrpc,
    validate_jsonrpc as validate_jsonrpc,
)


def error_response(
    code: int,
    message: str,
    request_id: Any,
    *,
    data: Any | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "error": error, "id": request_id}


def result_response(result: Any, request_id: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "result": result, "id": request_id}
