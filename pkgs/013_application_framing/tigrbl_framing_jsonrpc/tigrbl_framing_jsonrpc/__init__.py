from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from tigrbl_core._spec.framing import InvocationFraming
from tigrbl_core._spec.framing import ApplicationFrameCapabilities, StructuredFraming

CAPABILITIES = ApplicationFrameCapabilities(
    "jsonrpc", supports_batch=True, supported_codecs=("json",)
)


def _valid_jsonrpc_id(value: Any) -> bool:
    return value is None or (
        not isinstance(value, bool) and isinstance(value, (int, str))
    )


def _validate_jsonrpc_error(error: Any) -> None:
    if not isinstance(error, Mapping):
        raise ValueError("invalid jsonrpc framing payload")
    code = error.get("code")
    message = error.get("message")
    if (
        isinstance(code, bool)
        or not isinstance(code, int)
        or not isinstance(message, str)
    ):
        raise ValueError("invalid jsonrpc framing payload")


def _validate_jsonrpc_object(message: Any) -> None:
    if not isinstance(message, Mapping) or message.get("jsonrpc") != "2.0":
        raise ValueError("invalid jsonrpc framing payload")

    has_method = "method" in message
    has_result = "result" in message
    has_error = "error" in message

    if has_method:
        method = message.get("method")
        if not isinstance(method, str) or not method or has_result or has_error:
            raise ValueError("invalid jsonrpc framing payload")
        if "id" in message and not _valid_jsonrpc_id(message["id"]):
            raise ValueError("invalid jsonrpc framing payload")
        return

    if has_result == has_error or "id" not in message:
        raise ValueError("invalid jsonrpc framing payload")
    if not _valid_jsonrpc_id(message["id"]):
        raise ValueError("invalid jsonrpc framing payload")
    if has_error:
        _validate_jsonrpc_error(message["error"])


def _validate_jsonrpc_payload(data: Any) -> Any:
    if isinstance(data, list):
        if not data:
            raise ValueError("invalid jsonrpc framing payload")
        for message in data:
            _validate_jsonrpc_object(message)
        return data
    _validate_jsonrpc_object(data)
    return data


def _prepare_jsonrpc_payload(payload: Any) -> dict[str, Any] | list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        body = dict(payload)
        body.setdefault("jsonrpc", "2.0")
        _validate_jsonrpc_object(body)
        return body
    if isinstance(payload, Iterable) and not isinstance(
        payload, (str, bytes, bytearray, memoryview)
    ):
        batch: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, Mapping):
                raise ValueError("invalid jsonrpc framing payload")
            body = dict(item)
            body.setdefault("jsonrpc", "2.0")
            _validate_jsonrpc_object(body)
            batch.append(body)
        if not batch:
            raise ValueError("invalid jsonrpc framing payload")
        return batch
    raise ValueError("invalid jsonrpc framing payload")


def error_envelope(error: Mapping[str, Any], request_id: Any) -> dict[str, Any]:
    """Wrap an existing error, preserving extension fields and explicit null data."""
    return {"jsonrpc": "2.0", "error": dict(error), "id": request_id}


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
    return error_envelope(error, request_id)


def result_response(
    result: Any, request_id: Any, *, id_first: bool = False
) -> dict[str, Any]:
    """Preserve the id-first wire order of existing control records when requested."""
    if id_first:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    return {"jsonrpc": "2.0", "result": result, "id": request_id}


def selector(value):
    if not isinstance(value, Mapping) or value.get("jsonrpc") != "2.0":
        return None
    method = value.get("method")
    return method if isinstance(method, str) and method else None


def parameters(value):
    params = value.get("params")
    if params is None:
        return {}
    if not isinstance(params, (dict, list, tuple)):
        raise ValueError("Invalid params")
    return params


def expects_reply(value):
    return "id" in value


def correlation(value):
    return value.get("id") if isinstance(value, Mapping) else None


def batch(value):
    return value if isinstance(value, list) else None


_FAILURES = {
    "decode": (-32700, "Parse error"),
    "invalid": (-32600, "Invalid Request"),
    "unresolved": (-32601, "Method not found"),
    "parameters": (-32602, "Invalid params"),
    "internal": (-32603, "Internal error"),
}


def failure(reason, value=None, *, data=None):
    code, message = _FAILURES[reason]
    return error_response(code, message, correlation(value), data=data)


INVOCATION = InvocationFraming(
    selector,
    parameters,
    correlation,
    expects_reply,
    batch,
    result_response,
    error_envelope,
    failure,
    correlation_key="id",
)


def link(spec):
    """Bind object-to-envelope and envelope-to-object functions."""
    if spec.kind != "jsonrpc":
        raise ValueError("expected JSON-RPC application framing")
    return StructuredFraming(
        CAPABILITIES, prepare_jsonrpc, validate_jsonrpc, invocation=INVOCATION
    )


prepare_jsonrpc = _prepare_jsonrpc_payload
validate_jsonrpc = _validate_jsonrpc_payload
