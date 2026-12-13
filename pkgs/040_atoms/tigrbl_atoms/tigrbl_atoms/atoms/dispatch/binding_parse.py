from __future__ import annotations

import json
import uuid
from typing import Any, Mapping

from tigrbl_core._spec.binding_spec import RestRequestJson
from tigrbl_typing.status.exceptions import HTTPException

from ... import events as _ev
from ..ingress.jsonrpc_batch import execute_http_batch
from ...stages import Bound
from ...types import Atom, Ctx

ANCHOR = _ev.DISPATCH_BINDING_PARSE


def _dispatch_dict(ctx: Any) -> dict[str, object]:
    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        temp = {}
        setattr(ctx, "temp", temp)
    obj = temp.setdefault("dispatch", {})
    if isinstance(obj, dict):
        return obj
    temp["dispatch"] = {}
    return temp["dispatch"]


def rest_request_json_policy(
    plan: Any, protocol: str, selector: str
) -> RestRequestJson | None:
    indices = getattr(plan, "proto_indices", {})
    return indices.get(protocol, {}).get("request_json", {}).get(selector)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def parse_rest_request_json(
    body: bytes, content_type: str, policy: RestRequestJson
) -> dict | list | None:
    if not body:
        return None
    if content_type.partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected Content-Type application/json.")
    try:
        parsed = json.loads(body.decode("utf-8"), parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "Malformed JSON request body.") from exc
    expected_type = dict if policy.shape == "object" else list
    if not isinstance(parsed, expected_type):
        raise HTTPException(
            policy.wrong_shape_status, f"Expected a JSON {policy.shape}."
        )
    return parsed


def _coerce_json_body(body: object, hot: dict[str, object]) -> tuple[object, bool]:
    if not isinstance(body, (bytes, bytearray)):
        return body, False
    parsed = hot.get("parsed_json")
    loaded = bool(hot.get("parsed_json_loaded"))
    if not loaded:
        try:
            parsed = json.loads(bytes(body))
        except Exception:
            parsed = None
        hot["parsed_json"] = parsed
        hot["parsed_json_loaded"] = True
    return parsed, True


def _run(obj: object | None, ctx: Any) -> None:
    del obj
    dispatch = _dispatch_dict(ctx)
    temp = getattr(ctx, "temp", None)
    route = temp.setdefault("route", {}) if isinstance(temp, dict) else {}
    hot = temp.setdefault("hot", {}) if isinstance(temp, dict) else {}
    protocol = str(dispatch.get("binding_protocol", "") or "")
    body = getattr(ctx, "body", None)
    body_from_json_bytes = False
    dispatch["parsed_payload_is_normalized"] = False

    if isinstance(hot, dict):
        plan = getattr(ctx, "kernel_plan", None) or getattr(ctx, "plan", None)
        selector = str(dispatch.get("binding_selector") or "")
        policy = rest_request_json_policy(plan, protocol, selector)
        if policy is not None and isinstance(body, (bytes, bytearray, memoryview)):
            if hot.get("strict_json_policy") != policy:
                headers = getattr(ctx, "headers", {}) or {}
                hot["parsed_json"] = parse_rest_request_json(
                    bytes(body), str(headers.get("content-type", "")), policy
                )
                hot["parsed_json_loaded"] = True
                hot["strict_json_policy"] = policy
            body = hot["parsed_json"]
            body_from_json_bytes = True
        else:
            body, body_from_json_bytes = _coerce_json_body(body, hot)

    if not protocol and isinstance(body, list):
        endpoint = dispatch.get("endpoint") or route.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint:
            dispatch["parsed_payload"] = body
            if isinstance(route, dict):
                route["payload"] = body
            return
        is_jsonrpc_batch = all(
            isinstance(item, Mapping) and item.get("jsonrpc") == "2.0" for item in body
        )
        if is_jsonrpc_batch:
            dispatch["rpc_batch"] = [dict(item) for item in body]
            dispatch["parsed_payload"] = dispatch["rpc_batch"]
            if isinstance(route, dict):
                route["payload"] = dispatch["rpc_batch"]
            return

    if protocol.endswith(".jsonrpc"):
        if isinstance(body, Mapping):
            endpoint = str(
                dispatch.get("endpoint")
                or route.get("endpoint")
                or ""
            )
            method = body.get("method")
            if isinstance(temp, dict):
                temp["jsonrpc_request_id"] = body.get("id")
            dispatch["endpoint"] = endpoint
            dispatch.setdefault(
                "binding_selector",
                f"{endpoint}:{method}" if isinstance(method, str) and method else method,
            )
            dispatch["rpc"] = body if isinstance(body, dict) else dict(body)
            dispatch["rpc_method"] = method
            params = body.get("params", {})
            if isinstance(params, Mapping) and set(params) == {"params"}:
                dispatch.pop("binding_selector", None)
                egress = temp.setdefault("egress", {}) if isinstance(temp, dict) else {}
                if isinstance(egress, dict):
                    egress["transport_response"] = {
                        "status_code": 204,
                        "body": b"",
                    }
                if isinstance(route, dict):
                    route.pop("selector", None)
                    route["short_circuit"] = True
                    route["rpc_envelope"] = dispatch["rpc"]
                return
            dispatch["parsed_payload"] = params
            if isinstance(route, dict):
                route["selector"] = dispatch.get("binding_selector")
                route["endpoint"] = endpoint
                route["rpc_envelope"] = dispatch["rpc"]
        elif isinstance(body, list):
            dispatch["rpc_batch"] = [
                dict(item) if isinstance(item, Mapping) else item for item in body
            ]
            dispatch["parsed_payload"] = dispatch["rpc_batch"]
        if isinstance(route, dict):
            route["payload"] = body
    elif protocol.endswith(".rest"):
        query_payload = hot.get("query_payload") if isinstance(hot, dict) else None
        if not isinstance(query_payload, Mapping):
            query_payload = {}
            raw_query_string = hot.get("raw_query_string", b"") if isinstance(hot, dict) else b""
            if raw_query_string:
                query = getattr(ctx, "query", None)
                if isinstance(query, Mapping):
                    query_payload = {
                        str(k): v[0] if isinstance(v, list) and len(v) == 1 else v
                        for k, v in query.items()
                    }
            if isinstance(hot, dict) and query_payload:
                hot["query_payload"] = query_payload
        path_params = dispatch.get("path_params")
        path_payload = (
            {str(k): v for k, v in path_params.items()}
            if isinstance(path_params, Mapping)
            else {}
        )
        has_query_payload = bool(query_payload)
        has_path_params = bool(path_payload)
        if isinstance(body, list):
            # Bulk operation: inject path params into each item
            if has_path_params:
                coerced_params = {}
                for pk, pv in path_payload.items():
                    if isinstance(pv, str):
                        try:
                            coerced_params[pk] = uuid.UUID(pv)
                        except (ValueError, AttributeError):
                            coerced_params[pk] = pv
                    else:
                        coerced_params[pk] = pv
                for idx, item in enumerate(body):
                    if isinstance(item, Mapping):
                        merged = dict(coerced_params)
                        merged.update(item)
                        body[idx] = merged
            dispatch["parsed_payload"] = body
            dispatch["parsed_payload_is_normalized"] = bool(
                body_from_json_bytes and not has_path_params
            )
            if isinstance(route, dict):
                route["payload"] = body
                route["path_params"] = path_payload
        elif isinstance(body, Mapping):
            if not has_query_payload and not has_path_params:
                dispatch["parsed_payload"] = body
                dispatch["parsed_payload_is_normalized"] = bool(body_from_json_bytes)
                if isinstance(route, dict):
                    route["payload"] = body
            else:
                payload: dict[str, object] = {}
                if has_query_payload:
                    payload.update(query_payload)
                if has_path_params:
                    payload.update(path_payload)
                payload.update({str(k): v for k, v in body.items()})
                dispatch["parsed_payload"] = payload
                dispatch["parsed_payload_is_normalized"] = False
                if isinstance(route, dict):
                    route["payload"] = payload
        else:
            payload: dict[str, object] = {}
            if has_query_payload:
                payload.update(query_payload)
            if has_path_params:
                payload.update(path_payload)
            dispatch["parsed_payload"] = payload
            dispatch["parsed_payload_is_normalized"] = False
            if isinstance(route, dict):
                route["payload"] = payload
    else:
        dispatch["parsed_payload"] = body
        dispatch["parsed_payload_is_normalized"] = False
        if isinstance(route, dict):
            route["payload"] = body


class AtomImpl(Atom[Bound, Bound, Exception]):
    name = "dispatch.binding_parse"
    anchor = ANCHOR

    @staticmethod
    async def _execute_rpc_batch(
        ctx: Any, batch_payload: list[Any]
    ) -> list[dict[str, Any]]:
        raw = getattr(ctx, "raw", None)
        return await execute_http_batch(ctx, getattr(raw, "scope", None), batch_payload, {})

    async def __call__(self, obj: object | None, ctx: Ctx[Bound]) -> Ctx[Bound]:
        _run(obj, ctx)
        temp = getattr(ctx, "temp", None)
        dispatch = temp.get("dispatch") if isinstance(temp, dict) else None
        rpc_batch = dispatch.get("rpc_batch") if isinstance(dispatch, dict) else None
        if isinstance(rpc_batch, list):
            egress = temp.setdefault("egress", {}) if isinstance(temp, dict) else {}
            if isinstance(egress, dict):
                egress["transport_response"] = {
                    "status_code": 200,
                    "body": await self._execute_rpc_batch(ctx, rpc_batch),
                }
        return ctx


INSTANCE = AtomImpl()

__all__ = ["ANCHOR", "INSTANCE"]
