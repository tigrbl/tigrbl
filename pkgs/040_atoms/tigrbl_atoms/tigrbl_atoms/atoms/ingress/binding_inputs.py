"""Project binding-specific request bodies before generic slot extraction."""

import json
from ...transport_kinds import (
    TRANSPORT_KIND_CHANNEL,
    TRANSPORT_KIND_JSONRPC,
    TRANSPORT_KIND_REST,
)
from .jsonrpc_batch import reject_wrapper_keys
from tigrbl_atoms.atoms.dispatch.binding_parse import (
    parse_rest_request_json,
    rest_request_json_policy,
)

from typing import Any


def _active_transport_kind(hot: Any, fallback: int) -> int:
    protocol = str(
        hot.dispatch_binding_protocol or hot.route_protocol or hot.protocol or ""
    )
    if protocol.endswith(".jsonrpc"):
        return TRANSPORT_KIND_JSONRPC
    if protocol.endswith(".rest"):
        return TRANSPORT_KIND_REST
    if protocol in {"ws", "wss", "webtransport"} or hot.scope_type in {
        "websocket",
        "webtransport",
    }:
        return TRANSPORT_KIND_CHANNEL
    return fallback


def prepare_decoded_request(services, ctx, hot):
    """Keep hook-visible request bytes while reusing named stream parameters."""
    if (
        getattr(hot, "application_frame", None) is None
        or not isinstance(hot.route_payload, dict)
    ):
        return False
    if hot.raw_headers and not hot.content_type:
        hot.content_type = services._content_type_from_raw_headers(hot.raw_headers)
    if hot.scope_type == "http":
        # The selected binding already published its transport kind and body.
        if hot.path_params is None and hot.route_path_params is not None:
            hot.path_params = hot.route_path_params
        return True
    defer = getattr(services, "_defer_request", None)
    if defer is not None and defer(ctx, hot):
        return True
    request = services._ensure_hot_request(ctx, hot)
    if request is not None and hasattr(request, "body"):
        request.body = hot.body_bytes
    return True


async def prepare_request(services, ctx, hot, packed, program_id, param_shape_id):
    raw_scope = hot.raw_scope or {}
    if hot.raw_headers is None:
        hot.raw_headers = services._coerce_header_pairs(raw_scope)
    if not hot.content_type:
        hot.content_type = services._content_type_from_raw_headers(
            hot.raw_headers or ()
        )
    if not hot.raw_query_string:
        query_string = raw_scope.get("query_string", b"")
        if isinstance(query_string, (bytes, bytearray)):
            hot.raw_query_string = bytes(query_string)
    if hot.path_params is None and hot.route_path_params is not None:
        hot.path_params = hot.route_path_params
    hot.transport_kind_id = _active_transport_kind(hot, hot.transport_kind_id)
    plan = getattr(ctx, "kernel_plan", None)
    policy = None
    if hot.transport_kind_id == TRANSPORT_KIND_REST:
        if packed.rest_exact_route_to_program.get((hot.method, hot.path)) == program_id:
            policy = getattr(plan, "rest_exact_request_json", {}).get(
                hot.dispatch_binding_selector
            )
        else:
            policy = rest_request_json_policy(
                plan, hot.dispatch_binding_protocol, hot.dispatch_binding_selector
            )
    if (
        policy is None
        and param_shape_id < 0
        and hot.scope_type == "http"
        and hot.transport_kind_id == TRANSPORT_KIND_REST
        and hot.method in {"GET", "HEAD", "OPTIONS"}
        and (defer := getattr(services, "_defer_request", None)) is not None
        and defer(ctx, hot)
    ):
        return
    request = services._ensure_hot_request(ctx, hot)
    if policy is not None:
        body_bytes = await services._ensure_body_bytes(ctx, hot)
        if ctx.temp.get("hot", {}).get("strict_json_policy") != policy:
            hot.parsed_json = parse_rest_request_json(
                body_bytes, hot.content_type, policy
            )
            hot.parsed_json_loaded = True
        if param_shape_id < 0 and isinstance(hot.parsed_json, dict):
            hot.route_payload = hot.parsed_json
    if param_shape_id < 0:
        method = str(hot.method or "").upper()
        if policy is not None or method not in {"GET", "HEAD", "OPTIONS"}:
            body_bytes = await services._ensure_body_bytes(ctx, hot)
            if (
                request is not None
                and body_bytes is not None
                and hasattr(request, "body")
            ):
                request.body = body_bytes
            if policy is None and body_bytes and "json" in hot.content_type:
                try:
                    parsed = json.loads(body_bytes)
                except Exception:
                    parsed = None
                else:
                    if hot.transport_kind_id == TRANSPORT_KIND_REST:
                        cache = getattr(request, "_cache_ingress_json", None)
                        if cache is not None:
                            cache(body_bytes, parsed)
                hot.parsed_json = parsed
                hot.parsed_json_loaded = True
                if hot.transport_kind_id == TRANSPORT_KIND_JSONRPC and isinstance(
                    parsed, dict
                ):
                    hot.route_rpc_envelope = parsed
                    params = parsed.get("params", {})
                    hot.route_payload = params if isinstance(params, dict) else None
                elif isinstance(parsed, dict):
                    hot.route_payload = parsed
        return
    body_bytes = await services._ensure_body_bytes(ctx, hot)
    if request is not None and body_bytes is not None and hasattr(request, "body"):
        request.body = body_bytes
    if hot.transport_kind_id in {TRANSPORT_KIND_REST, TRANSPORT_KIND_JSONRPC}:
        if not hot.parsed_json_loaded:
            parsed = None
            if body_bytes and "json" in hot.content_type:
                try:
                    parsed = json.loads(body_bytes)
                except Exception:
                    parsed = None
            hot.parsed_json = parsed
            hot.parsed_json_loaded = True

    if hot.transport_kind_id == TRANSPORT_KIND_JSONRPC and isinstance(
        hot.parsed_json, dict
    ):
        rpc_envelope = hot.parsed_json
        hot.route_rpc_envelope = rpc_envelope
        hot.dispatch_rpc_envelope = rpc_envelope
        hot.dispatch_jsonrpc_request_id = rpc_envelope.get("id")
        method = rpc_envelope.get("method")
        hot.dispatch_rpc_method = method if isinstance(method, str) else None


def input_payload(hot, plan, *, decoded=False):
    if decoded:
        if plan.field_names:
            reject_wrapper_keys(hot.route_payload, field_names=plan.field_names)
        return hot.route_payload
    body_payload = hot.parsed_json
    if hot.transport_kind_id == TRANSPORT_KIND_JSONRPC and isinstance(
        body_payload, dict
    ):
        body_payload = body_payload.get("params", {})
    if hot.transport_kind_id == TRANSPORT_KIND_JSONRPC and plan.field_names:
        reject_wrapper_keys(
            body_payload,
            field_names=plan.field_names,
        )
    return body_payload


def validate_operation(ctx, hot):
    if hot.transport_kind_id == TRANSPORT_KIND_JSONRPC and isinstance(
        hot.parsed_json, dict
    ):
        schema = getattr(getattr(ctx, "opview", None), "schema_in", None)
        fields = tuple(getattr(schema, "fields", ()) or ())
        if fields:
            reject_wrapper_keys(hot.parsed_json.get("params", {}), field_names=fields)


def invalid_input(errors):
    from tigrbl_typing.status.exceptions import HTTPException
    from tigrbl_typing.status.mappings import status

    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=[dict(error) for error in errors],
    )
