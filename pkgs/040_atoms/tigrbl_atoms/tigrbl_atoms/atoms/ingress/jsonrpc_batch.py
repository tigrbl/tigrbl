from __future__ import annotations

from tigrbl_protocols import result_response

import json
from typing import Any, Mapping
from tigrbl_typing.status.exceptions import HTTPException
from .identity import invocation_identity
from ..transport.asgi._asgi_jsonrpc import _jsonrpc_error_payload

_WRAPPER_KEYS = frozenset({"data", "payload", "body", "item"})


def error_payload(
    ctx: Any,
    status_code: int,
    detail: Any,
    *,
    sanitize_detail: bool = False,
) -> dict[str, Any] | None:
    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        return None

    hot = dict.get(temp, "hot_ctx")
    rpc_id = temp.get("jsonrpc_request_id")
    is_jsonrpc = "jsonrpc_request_id" in temp
    if hot is not None:
        if hot.dispatch_jsonrpc_request_id is not None:
            rpc_id = hot.dispatch_jsonrpc_request_id
            is_jsonrpc = True
        protocol = hot.dispatch_binding_protocol or hot.route_protocol or hot.protocol
        if str(protocol).endswith(".jsonrpc"):
            is_jsonrpc = True
        for payload in (hot.route_rpc_envelope, hot.dispatch_rpc_envelope):
            if isinstance(payload, dict) and payload.get("jsonrpc") == "2.0":
                is_jsonrpc = True
                if rpc_id is None:
                    rpc_id = payload.get("id")
    if not is_jsonrpc:
        for section_key in ("route", "dispatch"):
            section = temp.get(section_key)
            if not isinstance(section, Mapping):
                continue
            for payload_key in ("rpc_envelope", "rpc"):
                payload = section.get(payload_key)
                if isinstance(payload, Mapping) and payload.get("jsonrpc") == "2.0":
                    is_jsonrpc = True
                    if rpc_id is None:
                        rpc_id = payload.get("id")

    if not is_jsonrpc:
        return None

    from tigrbl_typing.status.mappings import ERROR_MESSAGES, _HTTP_TO_RPC

    if sanitize_detail:
        status_code = 500
        detail = {"detail": "Internal error"}

    rpc_code = _HTTP_TO_RPC.get(int(status_code), -32603)
    data = dict(detail) if isinstance(detail, Mapping) else {"detail": detail}
    return _jsonrpc_error_payload(
        rpc_code, ERROR_MESSAGES.get(rpc_code, "Internal error"), rpc_id, data=data
    )


def reject_wrapper_keys(payload: Any, *, field_names: tuple[str, ...]) -> None:
    allowed_wrapper_keys = set(field_names) & set(_WRAPPER_KEYS)

    def _check_mapping(item: Mapping[str, Any]) -> None:
        disallowed = sorted(
            key
            for key in item
            if key in _WRAPPER_KEYS and key not in allowed_wrapper_keys
        )
        if disallowed:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "Wrapper keys are not allowed; params must match the operation schema.",
                    "disallowed_keys": disallowed,
                },
            )

    if isinstance(payload, Mapping):
        _check_mapping(payload)
        return

    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, Mapping):
                _check_mapping(item)


async def execute_batch(
    ctx: Any,
    hot: Any,
    batch_payload: list[Any],
) -> list[dict[str, Any]]:
    parent_identity = invocation_identity(ctx.temp.get("identity", {}))
    ctx.temp["identity"] = parent_identity
    return await execute_http_batch(ctx, hot.raw_scope, batch_payload, parent_identity)


async def execute_http_batch(
    ctx: Any,
    raw_scope: Any,
    batch_payload: list[Any],
    parent_identity: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Dispatch each item through the HTTP operation chain and collect replies."""
    router_or_app = getattr(ctx, "router", None) or getattr(ctx, "app", None)
    scope = dict(raw_scope) if isinstance(raw_scope, Mapping) else {}
    if scope:
        scope["method"] = "POST"
        headers = list(scope.get("headers", ()) or ())
        if not any(
            bytes(key).lower() == b"content-type"
            for key, _value in headers
            if isinstance(key, (bytes, bytearray))
        ):
            headers.append((b"content-type", b"application/json"))
        scope["headers"] = headers
    responses: list[dict[str, Any]] = []

    for item_index, item in enumerate(batch_payload):
        if not isinstance(item, Mapping):
            responses.append(_jsonrpc_error_payload(-32600, "Invalid Request", None))
            continue

        rpc_id = item.get("id")
        method = item.get("method")
        if not isinstance(method, str):
            responses.append(_jsonrpc_error_payload(-32601, "Method not found", rpc_id))
            continue

        if not callable(router_or_app) or not scope:
            responses.append(
                _jsonrpc_error_payload(
                    -32603,
                    "Internal error",
                    rpc_id,
                    data={"detail": "RPC invoker unavailable."},
                )
            )
            continue

        body = json.dumps(dict(item), separators=(",", ":")).encode("utf-8")
        messages = [{"type": "http.request", "body": body, "more_body": False}]
        sent: list[dict[str, Any]] = []

        try:

            async def _receive() -> dict[str, Any]:
                if messages:
                    return messages.pop(0)
                return {"type": "http.request", "body": b"", "more_body": False}

            async def _send(message: dict[str, Any]) -> None:
                sent.append(dict(message))

            child_scope = dict(scope)
            child_state = dict(scope.get("state") or {})
            child_scope["state"] = child_state
            item_identity = {
                key: value
                for key, value in parent_identity.items()
                if key != "attempt_id"
            }
            item_identity["rpc_item_index"] = item_index
            if "id" in item:
                item_identity["rpc_id"] = rpc_id
            child_state["_tigrbl_rpc_batch_item"] = item_identity
            await router_or_app(child_scope, _receive, _send)
        except Exception as exc:
            responses.append(
                _jsonrpc_error_payload(
                    -32603, "Internal error", rpc_id, data={"detail": str(exc)}
                )
            )
            continue

        body_parts = [
            message.get("body", b"")
            for message in sent
            if message.get("type") == "http.response.body"
        ]
        response_body = b"".join(
            bytes(part) if isinstance(part, (bytes, bytearray)) else b""
            for part in body_parts
        )
        if not response_body:
            continue
        try:
            decoded = json.loads(response_body.decode("utf-8"))
        except Exception:
            decoded = _jsonrpc_error_payload(
                -32603,
                "Internal error",
                rpc_id,
                data={"detail": response_body.decode("utf-8", errors="replace")},
            )
        if isinstance(decoded, Mapping):
            response = dict(decoded)
            if response.get("id") is None:
                response["id"] = rpc_id
            error = response.get("error")
            if isinstance(error, dict):
                data = error.get("data")
                detail = data.get("detail") if isinstance(data, Mapping) else None
                if detail == "No runtime operation matched request.":
                    error["code"] = -32601
                    error["message"] = "Method not found"
            responses.append(response)
            continue
        responses.append(result_response(decoded, rpc_id))

    return responses
