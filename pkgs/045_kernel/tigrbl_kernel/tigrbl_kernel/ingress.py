"""Ingress continuations select a program or finish a protocol response."""

from collections.abc import Mapping

from tigrbl_atoms.atoms.ingress import jsonrpc_batch, route
from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.transport import asgi
from tigrbl_atoms.atoms.transport.asgi._asgi_jsonrpc import _jsonrpc_error_payload

from .asgi_dispatch import select_asgi_operation_miss


_UNRESOLVED = object()


def _bind_method(services, ctx, plan, packed, hot, endpoint):
    index = route.select_jsonrpc_method(services, ctx, plan, hot, endpoint)
    runtime = getattr(services, "runtime", None)
    if (
        index >= 0
        and getattr(plan, "packed", None) is packed
        and not getattr(runtime, "trace_atoms", False)
        and not getattr(runtime, "trace_sink", None)
    ):
        bind = getattr(services.selectors, "rpc_operation", None)
        if bind is not None:
            ctx.temp["_bound_operation"] = bind(
                plan, index, services.link_operation
            )
    return index


async def select_program(
    services, ctx, env, plan, packed, hot, *, endpoint=_UNRESOLVED
):
    if hot.scope_type == "webtransport":
        selection = ctx.temp.get("webtransport_selection")
        if selection is not None:
            return selection.program_id
        return route.prime_webtransport_program(services, ctx, env, plan, packed)
    program_id = services._require_program_id_from_ctx(ctx)
    if program_id >= 0:
        return program_id
    if hot.scope_type == "http":
        # The exact-scope atom has already ruled out an exact REST match.
        if not getattr(hot, "ingress_endpoint", None):
            program_id = route.prime_exact_route_program(services, ctx, env, packed, hot)
        if program_id < 0 and endpoint is not _UNRESOLVED:
            if not endpoint:
                return -1
            return _bind_method(services, ctx, plan, packed, hot, endpoint)
        if program_id < 0:
            program_id = await route.prime_exact_jsonrpc_program(
                services, ctx, env, plan, packed
            )
    elif hot.scope_type == "websocket":
        program_id = route.prime_exact_channel_program(services, ctx, env, plan, packed)
    return program_id


async def resolve_ingress(services, ctx, env, plan, packed, hot):
    temp = ctx.temp
    # Session ingress has already projected identity, method, and lane state.
    if hot.scope_type == "webtransport":
        selection = temp.get("webtransport_selection")
        if selection is not None and selection.program_id >= 0:
            if temp.get("program_id") != selection.program_id:
                temp["program_id"] = selection.program_id
            return selection.program_id
    endpoint = None
    if hot.scope_type == "http" and str(hot.method or "").upper() == "POST":
        endpoint = getattr(
            hot, "ingress_endpoint", None
        ) or route.resolve_jsonrpc_endpoint_for_path(services, ctx, hot)
    if endpoint:
        await route.prepare_jsonrpc_request(services, ctx, hot)
        if (
            isinstance(hot.parsed_json, Mapping)
            and hot.parsed_json.get("jsonrpc") == "2.0"
        ):
            raw_identity = temp.get("identity")
            if raw_identity:
                temp["identity"] = invocation_identity(
                    raw_identity,
                    rpc_envelope=hot.parsed_json,
                )
            params = hot.parsed_json.get("params", {})
            if isinstance(params, Mapping) and len(params) == 1 and "params" in params:
                egress = temp.setdefault("egress", {})
                if isinstance(egress, dict):
                    egress["transport_response"] = {
                        "status_code": 204,
                        "body": b"",
                    }
                hot.route_short_circuit = True
                hot.route_rpc_envelope = dict(hot.parsed_json)
                hot.dispatch_rpc_envelope = dict(hot.parsed_json)
                _, _send_transport_response = asgi.channel_senders()
                await _send_transport_response(env, ctx)
                return
        if isinstance(hot.parsed_json, list):
            _send_json, _ = asgi.channel_senders()
            await _send_json(
                env,
                200,
                await jsonrpc_batch.execute_batch(ctx, hot, hot.parsed_json),
            )
            return

    if (endpoint and getattr(hot, "ingress_endpoint", None) == endpoint
            and services._require_program_id_from_ctx(ctx) < 0):
        program_id = _bind_method(services, ctx, plan, packed, hot, endpoint)
    else:
        program_id = await select_program(
            services, ctx, env, plan, packed, hot, endpoint=endpoint
        )
    if program_id >= 0 and hot.scope_type in {"websocket", "webtransport"}:
        temp["program_id"] = program_id
        return program_id
    wt_selection = temp.get("webtransport_selection")
    disposition = getattr(wt_selection, "disposition", None)
    if program_id < 0 and disposition != "lifecycle":
        StatusDetailError, _ = services._resolve_error_helpers()
        try:
            program_id = await services._probe_ingress_for_program(ctx, plan, packed)
        except StatusDetailError as exc:
            if hot.scope_type != "http":
                raise
            temp.setdefault("egress", {})["transport_response"] = {
                "status_code": exc.status_code,
                "headers": exc.headers,
                "body": {"detail": exc.detail},
            }
    if program_id < 0:
        _send_json, _send_transport_response = asgi.channel_senders()
        rpc_envelope = getattr(wt_selection, "rpc_envelope", None)
        if disposition in {"method_not_found", "invalid_jsonrpc"}:
            ctx.result = _jsonrpc_error_payload(
                -32601 if disposition == "method_not_found" else -32600,
                "Method not found"
                if disposition == "method_not_found"
                else "Invalid Request",
                rpc_envelope.get("id") if isinstance(rpc_envelope, Mapping) else None,
            )
        if disposition in {
            "lifecycle",
            "method_not_found",
            "invalid_jsonrpc",
        } or isinstance(hot.egress_transport_response, dict):
            await _send_transport_response(env, ctx)
            return

        miss = select_asgi_operation_miss(
            hot.scope_type, method_not_allowed=hot.route_method_not_allowed
        )
        if miss.close_event is not None:
            send = getattr(env, "send", None)
            if callable(send):
                await send({"type": miss.close_event, "code": miss.status_code})
        else:
            await _send_json(env, miss.status_code, {"detail": miss.detail})
        return

    temp["program_id"] = program_id
    # Route selection already projects lane and invocation identity on receives.
    current_identity = temp.get("identity")
    if current_identity and (
        "invocation_id" not in current_identity or "attempt_id" not in current_identity
    ):
        if hot.scope_type == "http" or (
            hot.scope_type == "webtransport"
            and str((ctx.get("channel_message") or {}).get("type", "")).endswith(
                ".receive"
            )
        ):
            temp["identity"] = invocation_identity(current_identity)

    return program_id
