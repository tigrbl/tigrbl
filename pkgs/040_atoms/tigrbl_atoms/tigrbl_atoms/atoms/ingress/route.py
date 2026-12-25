"""Populate the shared invocation context from a selected binding."""

from __future__ import annotations
from collections.abc import Mapping
from typing import Any
from tigrbl_core.config.constants import __JSONRPC_DEFAULT_ENDPOINT_MAPPINGS__
from ...transport_kinds import (
    TRANSPORT_KIND_CHANNEL,
    TRANSPORT_KIND_JSONRPC,
    TRANSPORT_KIND_REST,
)
from .envelopes import JSONRPC, JSON_RECORD
from .identity import invocation_identity, webtransport_lane_identity


def prime_webtransport_program(
    services,
    ctx: Any,
    env: Any,
    plan: Any,
    packed: Any,
) -> int:
    del packed
    hot = services._ensure_hot_ctx(ctx, env)
    if hot.scope_type != "webtransport" or not hot.path:
        return -1
    message = ctx.get("channel_message")
    if not isinstance(message, Mapping):
        return -1

    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        return -1
    selection = services.selectors.select_stream_program(
        plan, path=hot.path, message=message
    )
    return project_webtransport_program(ctx, env, temp, hot, message, selection)


def project_webtransport_program(ctx, env, temp, hot, message, selection):
    """Populate invocation slots before wrapping the operation context."""
    temp["webtransport_selection"] = selection
    temp.setdefault("realtime", {})["subscription_ack_version"] = (
        selection.subscription_ack_version
    )
    identity = temp.get("identity")
    scope = getattr(env, "scope", None)
    if identity and isinstance(scope, dict):
        # An eager drain may have advanced identity beyond the selected payload.
        state = getattr(ctx.get("channel"), "state", None)
        if (
            not state
            or state.get("last_event") is not message
            or state.get("identity") is not identity
        ):
            identity = webtransport_lane_identity(scope, message, identity)
        if selection.lane == "session" or str(message.get("type", "")).endswith(
            ".receive"
        ):
            identity = invocation_identity(
                identity, rpc_envelope=selection.rpc_envelope
            )
        temp["identity"] = identity
    if selection.path_params is None and selection.program_id < 0:
        return -1
    route = temp.setdefault("route", {})
    dispatch = temp.setdefault("dispatch", {})
    if selection.path_params is not None:
        path_params = dict(selection.path_params)
        hot.path_params = path_params
        hot.route_path_params = path_params
        route["path_params"] = path_params
        dispatch["path_params"] = path_params
        channel = ctx.get("channel")
        if channel is not None:
            channel.path_params = path_params

    if selection.program_id < 0:
        return -1

    protocol = (
        "webtransport.jsonrpc" if selection.rpc_envelope is not None else "webtransport"
    )
    selector = hot.path
    if selection.rpc_envelope is not None:
        frame = getattr(selection, "frame", None) or JSONRPC
        rpc_method = getattr(selection, "frame_selector", None)
        if rpc_method is None:
            rpc_method = frame.selector(selection.rpc_envelope)
        selector = getattr(selection, "selector", None) or f"{hot.path}:{rpc_method}"
        try:
            params = (
                frame.payload(selection.rpc_envelope)
                if selection.rpc_envelope.get("params") is not None
                else None
            )
        except ValueError:
            params = None
        hot.parsed_json = dict(selection.rpc_envelope)
        hot.parsed_json_loaded = True
        hot.route_rpc_envelope = hot.dispatch_rpc_envelope = hot.parsed_json
        hot.dispatch_jsonrpc_request_id = frame.correlation(selection.rpc_envelope)
        hot.dispatch_rpc_method = rpc_method if isinstance(rpc_method, str) else None
        hot.route_payload = dict(params) if isinstance(params, Mapping) else {}
        route["rpc_envelope"] = dict(selection.rpc_envelope)
        route["payload"] = hot.route_payload
        dispatch["rpc"] = dict(selection.rpc_envelope)
        dispatch["rpc_method"] = rpc_method
        dispatch["parsed_payload"] = hot.route_payload
        # Only named parameters are compatible with compiled mapping input.
        body = ctx.get("body")
        if type(params) is dict and isinstance(body, bytes) and rpc_method:
            hot.channel_delivery = True
            hot.application_frame = frame
            hot.frame_value = hot.parsed_json
            hot.body_bytes = body
            hot.body_view = memoryview(hot.body_bytes)

    program_id = int(selection.program_id)
    hot.program_id = program_id
    hot.route_program_id = program_id
    hot.route_opmeta_index = program_id
    hot.route_protocol = protocol
    hot.route_selector = selector
    hot.dispatch_binding_protocol = protocol
    hot.dispatch_binding_selector = selector
    hot.dispatch_channel_protocol = "webtransport"
    hot.dispatch_channel_selector = hot.path
    hot.transport_kind_id = (
        TRANSPORT_KIND_JSONRPC
        if selection.rpc_envelope is not None
        else TRANSPORT_KIND_CHANNEL
    )
    temp["program_id"] = program_id
    route["program_id"] = route["opmeta_index"] = program_id
    route["protocol"] = dispatch["binding_protocol"] = protocol
    route["selector"] = dispatch["binding_selector"] = selector
    dispatch["channel_protocol"] = "webtransport"
    dispatch["channel_selector"] = hot.path
    ctx["path"] = hot.path
    return program_id


def prime_exact_channel_program(
    services,
    ctx: Any,
    env: Any,
    plan: Any,
    packed: Any,
) -> int:
    hot = services._ensure_hot_ctx(ctx, env)
    if hot.scope_type not in {"websocket", "webtransport"} or not hot.path:
        return -1
    if hot.scope_type == "websocket" and hot.protocol:
        program_id = services.selectors.exact_session(
            plan, packed, hot.protocol, hot.path
        )
    else:
        program_id = -1
    if program_id < 0:
        program_id = _resolve_program_id_from_channel(ctx, plan)
    if program_id < 0:
        return -1
    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        return -1
    proto_to_id = getattr(packed, "proto_to_id", None)
    selector_to_id = getattr(packed, "selector_to_id", None)
    route_protocol = hot.protocol
    route_selector = hot.selector
    if hot.scope_type == "webtransport":
        route_protocol = "webtransport"
        route_selector = hot.path
    if type(proto_to_id) is dict or isinstance(proto_to_id, Mapping):
        proto_id = services._coerce_int(proto_to_id.get(route_protocol))
        if proto_id is not None:
            hot.proto_id = proto_id
    if type(selector_to_id) is dict or isinstance(selector_to_id, Mapping):
        selector_id = services._coerce_int(selector_to_id.get(route_selector))
        if selector_id is not None:
            hot.selector_id = selector_id
    hot.program_id = program_id
    hot.route_program_id = program_id
    hot.route_opmeta_index = program_id
    if not hot.route_protocol:
        hot.route_protocol = route_protocol
    if not hot.route_selector:
        hot.route_selector = route_selector
    if not hot.dispatch_channel_protocol:
        hot.dispatch_channel_protocol = hot.route_protocol or route_protocol
    if not hot.dispatch_channel_selector:
        hot.dispatch_channel_selector = hot.route_selector or route_selector
    hot.transport_kind_id = TRANSPORT_KIND_CHANNEL
    ctx.path = hot.path
    temp["program_id"] = program_id
    return program_id


def resolve_frame_endpoint(services, ctx: Any, hot: Any) -> str | None:
    path = services.selectors.normalize_jsonrpc_mount_path(hot.path)
    for owner_key in ("router", "app"):
        owner = getattr(ctx, owner_key, None)
        if owner is None and hasattr(ctx, "get"):
            owner = ctx.get(owner_key)
        mounts = getattr(owner, "_jsonrpc_endpoint_mounts", None)
        if isinstance(mounts, Mapping):
            endpoint = (
                mounts.get(path) or mounts.get(hot.path) or mounts.get(f"{path}/")
            )
            if isinstance(endpoint, str) and endpoint:
                return endpoint
    for endpoint, mapped_path in __JSONRPC_DEFAULT_ENDPOINT_MAPPINGS__.items():
        if path == services.selectors.normalize_jsonrpc_mount_path(str(mapped_path)):
            return str(endpoint)
    return None


async def prime_frame_program(
    services,
    ctx: Any,
    env: Any,
    plan: Any,
    packed: Any,
) -> int:
    hot = services._ensure_hot_ctx(ctx, env)
    if hot.scope_type != "http" or str(hot.method or "").upper() != "POST":
        return -1

    endpoint = getattr(hot, "ingress_endpoint", None)
    if not endpoint or getattr(hot, "ingress_methods", None) is None:
        endpoint = resolve_jsonrpc_endpoint_for_path(services, ctx, hot)
    if not endpoint:
        return -1

    await prepare_jsonrpc_request(services, ctx, hot)
    return select_frame_operation(services, ctx, plan, hot, endpoint)


async def prepare_jsonrpc_request(services, ctx, hot):
    body_bytes = await services._ensure_body_bytes(ctx, hot)
    # A newly materialized request takes the buffered body from hot directly.
    defer = getattr(services, "_defer_request", None)
    if defer is None or not defer(ctx, hot):
        request = services._ensure_hot_request(ctx, hot)
        if request is not None and body_bytes is not None and hasattr(request, "body"):
            request.body = body_bytes

    if not hot.parsed_json_loaded:
        parsed = None
        if body_bytes:
            try:
                parsed = JSON_RECORD.codec.decode(body_bytes)
            except Exception:
                parsed = None
        hot.parsed_json = parsed
        hot.parsed_json_loaded = True


def select_frame_operation(services, ctx, plan, hot, endpoint):
    """Select only within the current mount, preserving the preset's legacy views."""
    frame = getattr(hot, "endpoint_frame", None) or JSONRPC
    value = hot.parsed_json
    method = frame.selector(value)
    if method is None:
        return -1

    methods = getattr(hot, "ingress_methods", None)
    if methods is not None and hot.ingress_endpoint == endpoint:
        entry = methods.get(method)
        if entry is None:
            return -1
    elif callable(select := getattr(services.selectors, "jsonrpc_method", None)):
        entry = select(plan, endpoint, method)
        if entry is None:
            return -1
    else:
        routes = services.selectors.jsonrpc_routes(plan)
        endpoint_bucket = routes.get(endpoint)
        if not isinstance(endpoint_bucket, Mapping):
            return -1
        entry = endpoint_bucket.get(method)
        if not (
            isinstance(entry, tuple)
            and len(entry) == 3
            and isinstance(entry[0], int)
            and isinstance(entry[1], str)
            and isinstance(entry[2], str)
        ):
            return -1

    program_id, binding_protocol, binding_selector = entry
    program_id = int(program_id)
    hot.program_id = hot.route_program_id = hot.route_opmeta_index = program_id
    hot.route_protocol = binding_protocol
    hot.route_selector = binding_selector
    hot.dispatch_binding_protocol = binding_protocol
    hot.dispatch_binding_selector = binding_selector
    try:
        params = frame.payload(value)
    except ValueError:
        # The full input chain owns invalid-parameter responses.
        params = None
    if frame is JSONRPC:
        hot.dispatch_jsonrpc_request_id = frame.correlation(value)
        hot.dispatch_rpc_method = method
        hot.route_rpc_envelope = hot.dispatch_rpc_envelope = value
        hot.transport_kind_id = TRANSPORT_KIND_JSONRPC
        if value.get("params") is None:
            params = None
    hot.route_payload = params if isinstance(params, dict) else None
    if type(params) is dict:
        hot.application_frame = frame
        hot.frame_value = value

    temp = getattr(ctx, "temp", None)
    if isinstance(temp, dict):
        temp["program_id"] = program_id

    ctx.method = hot.method
    ctx.path = hot.path
    ctx.selector = binding_selector
    ctx.endpoint = endpoint
    return program_id


def prime_exact_route_program(
    services, ctx: Any, env: Any, packed: Any, hot=None
) -> int:
    if hot is None:
        hot = services._ensure_hot_ctx(ctx, env)
    if hot.scope_type != "http" or not hot.method or not hot.path:
        return -1
    program_id = services.selectors.exact_route(packed, hot.method, hot.path)
    if program_id < 0:
        return -1

    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        return -1

    proto_to_id = getattr(packed, "proto_to_id", None)
    selector_to_id = getattr(packed, "selector_to_id", None)
    if type(proto_to_id) is dict or isinstance(proto_to_id, Mapping):
        proto_id = services._coerce_int(proto_to_id.get(hot.protocol))
        if proto_id is not None:
            hot.proto_id = proto_id
    if type(selector_to_id) is dict or isinstance(selector_to_id, Mapping):
        selector_id = services._coerce_int(selector_to_id.get(hot.selector))
        if selector_id is not None:
            hot.selector_id = selector_id
    hot.program_id = program_id
    hot.route_program_id = program_id
    hot.route_opmeta_index = program_id
    if not hot.route_protocol:
        hot.route_protocol = hot.protocol
    if not hot.route_selector:
        hot.route_selector = hot.selector
    if not hot.dispatch_binding_protocol:
        hot.dispatch_binding_protocol = hot.route_protocol or hot.protocol
    if not hot.dispatch_binding_selector:
        hot.dispatch_binding_selector = hot.route_selector or hot.selector
    hot.transport_kind_id = TRANSPORT_KIND_REST

    ctx.method = hot.method
    ctx.path = hot.path
    temp["program_id"] = program_id
    return program_id


def _resolve_program_id_from_channel(
    ctx: Any,
    plan: Any,
) -> int:
    channel = ctx.get("channel")
    protocol = getattr(channel, "protocol", None)
    path = getattr(channel, "path", None)
    if not (isinstance(protocol, str) and isinstance(path, str) and path):
        return -1

    bucket = plan.proto_indices.get(protocol)
    if not isinstance(bucket, Mapping):
        return -1
    exact_bucket = bucket.get("exact")
    if isinstance(exact_bucket, Mapping):
        maybe = exact_bucket.get(path)
        if isinstance(maybe, int):
            return maybe
    templated_bucket = bucket.get("templated")
    if isinstance(templated_bucket, list):
        for entry in templated_bucket:
            if not isinstance(entry, Mapping):
                continue
            pattern = entry.get("pattern")
            meta_index = entry.get("meta_index")
            if hasattr(pattern, "match") and isinstance(meta_index, int):
                matched = pattern.match(path)
                if matched is not None:
                    channel = ctx.get("channel")
                    if channel is not None:
                        channel.path_params = matched.groupdict()
                    temp = getattr(ctx, "temp", None)
                    if isinstance(temp, dict):
                        temp.setdefault("dispatch", {})["path_params"] = (
                            matched.groupdict()
                        )
                        temp.setdefault("route", {})["path_params"] = (
                            matched.groupdict()
                        )
                    return meta_index
    return -1


async def finish_endpoint_request(services, ctx, hot, env):
    """Apply the HTTP preset's compatibility responses before unary dispatch."""
    await prepare_jsonrpc_request(services, ctx, hot)
    value = hot.parsed_json
    frame = getattr(hot, "endpoint_frame", None) or JSONRPC
    batch = frame.batch(value)
    if batch is not None:
        from ..transport import asgi
        from .jsonrpc_batch import execute_batch

        send_json, _ = asgi.channel_senders()
        await send_json(env, 200, await execute_batch(ctx, hot, batch))
        return True
    if (
        frame is not JSONRPC
        or not isinstance(value, Mapping)
        or value.get("jsonrpc") != "2.0"
    ):
        return False
    temp = ctx.temp
    identity = temp.get("identity")
    if identity:
        temp["identity"] = invocation_identity(identity, rpc_envelope=value)
    params = value.get("params")
    if not (isinstance(params, Mapping) and len(params) == 1 and "params" in params):
        return False
    egress = temp.setdefault("egress", {})
    if isinstance(egress, dict):
        egress["transport_response"] = {"status_code": 204, "body": b""}
    hot.route_short_circuit = True
    hot.route_rpc_envelope = dict(value)
    hot.dispatch_rpc_envelope = dict(value)
    from ..transport import asgi

    _, send_response = asgi.channel_senders()
    await send_response(env, ctx)
    return True


def finish_channel_selection(ctx, selection):
    disposition = getattr(selection, "disposition", None)
    if disposition == "lifecycle":
        return True
    if disposition not in ("method_not_found", "invalid_jsonrpc"):
        return False
    reason = "unresolved" if disposition == "method_not_found" else "invalid"
    frame = getattr(selection, "frame", None) or JSONRPC
    ctx.result = frame.failure(reason, getattr(selection, "rpc_envelope", None))
    return True


# Public compatibility names used by existing mount adapters.
resolve_jsonrpc_endpoint_for_path = resolve_frame_endpoint
prime_exact_jsonrpc_program = prime_frame_program
select_jsonrpc_method = select_frame_operation
