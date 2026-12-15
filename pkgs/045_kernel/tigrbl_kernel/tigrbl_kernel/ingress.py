"""Ingress continuations select a program or finish a protocol response."""

from tigrbl_atoms.atoms.ingress import route
from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.transport import asgi

from .asgi_dispatch import select_asgi_operation_miss


_UNRESOLVED = object()


def _bind_method(services, ctx, plan, packed, hot, endpoint):
    index = route.select_frame_operation(services, ctx, plan, hot, endpoint)
    runtime = getattr(services, "runtime", None)
    if (
        index >= 0
        and getattr(plan, "packed", None) is packed
        and not getattr(runtime, "trace_atoms", False)
        and not getattr(runtime, "trace_sink", None)
    ):
        bind = getattr(services.selectors, "bound_operation", None)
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
            program_id = await route.prime_frame_program(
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
        ) or route.resolve_frame_endpoint(services, ctx, hot)
    if endpoint and await route.finish_endpoint_request(services, ctx, hot, env):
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
    wt_selection = dict.get(temp, "webtransport_selection")
    disposition = getattr(wt_selection, "disposition", None)
    if program_id < 0 and hot.scope_type == "http" and getattr(plan, "has_transfer_templates", False):
        # Generic probing reads the body before resolving path parameters.
        # Select the same first matching template without a second dispatch.
        for proto, bucket in plan.proto_indices.items():
            if not proto.endswith(".rest"):
                continue
            for row in bucket["templated"]:
                if row["method"] != hot.method:
                    continue
                match = row["pattern"].match(hot.path)
                if match is None:
                    continue
                index = row["meta_index"]
                policy = plan.opmeta[index].transfer
                if policy is not None and policy.mode == "incremental":
                    from tigrbl_atoms.atoms.transport.http_bytes import HttpBytes
                    from tigrbl_atoms.transport_kinds import TRANSPORT_KIND_REST
                    ctx["stream"] = HttpBytes(hot.raw_receive, policy)
                    hot.body_bytes = b""
                    temp.setdefault("hot", {})["body_bytes"] = b""
                    hot.path_params = hot.route_path_params = ctx["path_params"] = match.groupdict()
                    hot.program_id = hot.route_program_id = hot.route_opmeta_index = index
                    hot.route_protocol = hot.dispatch_binding_protocol = proto
                    hot.route_selector = hot.dispatch_binding_selector = row["selector"]
                    hot.transport_kind_id = TRANSPORT_KIND_REST
                    ctx.method, ctx.path = hot.method, hot.path
                    temp["program_id"] = index
                    program_id = index
                break
            else:
                continue
            break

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
        if route.finish_channel_selection(ctx, wt_selection) or isinstance(
            hot.egress_transport_response, dict
        ):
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
    publish_invocation_identity(temp, hot, ctx)
    return program_id


def publish_invocation_identity(temp, hot, ctx):
    # Route selection already projects lane and invocation identity on receives.
    current_identity = dict.get(temp, "identity")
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
