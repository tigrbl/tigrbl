from __future__ import annotations

__all__ = [
    "http_stream",
    "http_unary",
    "lifespan",
    "sse",
    "static_files",
    "websocket",
]


async def _invoke_selected(
    invoke,
    acquire,
    router,
    plan,
    index,
    linked,
    key,
    payload,
    *,
    ctx,
    defer_response,
    cleanup,
    db=None,
):
    """Execute the selected chain and keep its DB alive through completion."""
    import inspect
    from collections.abc import Mapping

    meta = plan.opmeta[index]
    if db is None:
        db, release = acquire(router=router, model=meta.model, op_alias=meta.alias)
        if release is not None:

            async def release_db():
                result = release()
                if inspect.isawaitable(result):
                    await result

            cleanup.push_async_callback(release_db)

    def finalize(complete, operation_ctx):
        # The executor builds a private context. Publish its response state
        # to this invocation only, including any error staged by the atoms.
        ctx["temp"] = operation_ctx.get("temp", {})
        defer_response(complete)

    seed = dict(ctx, payload=payload, target=meta.target, router=router)
    if key and isinstance(payload, Mapping) and key in payload:
        seed["path_params"] = {key: payload[key]}
    if not isinstance(payload, dict):
        linked = None
    if linked is not None:
        seed["kernel_plan"] = plan
        plans = getattr(getattr(linked, "packed", None), "hot_op_plans", ())
        if seed.get("opview") is None and index < len(plans):
            seed["opview"] = plans[index].opview
    return await invoke(
        model=meta.model,
        alias=meta.alias,
        db=db,
        ctx=seed,
        phases=plan.phase_chains[index],
        linked=linked,
        defer_response=finalize,
    )


def bind_session_handler(
    transport, protocol, router, *, path, invoke, acquire, realtime_broker=None
):
    """Link a declared carrier to the operation executor before requests arrive."""
    if transport not in {"ws", "wss"} or protocol != "jsonrpc":
        raise ValueError(f"unsupported session binding {transport}/{protocol}")
    from .websocket import build_websocket_jsonrpc_session_handler
    from functools import partial

    def resolve(ctx, method, *, defer_response, cleanup):
        # A carrier owns one plan. Never cache record data or completion callbacks.
        bindings = ctx["temp"].setdefault("bound_operations", {})
        if method not in bindings:
            plan = ctx["kernel_plan"]
            bucket = plan.proto_indices.get(transport, {})
            row = bucket.get("rpc_methods", {}).get(path, {}).get(method)
            if row is None:
                return None
            index = row["meta_index"]
            meta = plan.opmeta[index]
            link = ctx.get("link_operation")
            from ..packed_access import BoundOperation

            linked = BoundOperation.resolve(plan, index, link)
            cache = getattr(plan, "_session_bindings", {})
            target = (transport, path, method)
            if target not in cache:
                table = getattr(meta.model, "__table__", None)
                columns = tuple(table.primary_key.columns) if table is not None else ()
                key = columns[0].name if len(columns) == 1 else None
                cache[target] = (
                    key,
                    dict(row, requires_db=getattr(meta, "requires_db", None)),
                )
            key, policy = cache[target]
            bound = partial(
                _invoke_selected, invoke, acquire, router, plan, index, linked, key
            )
            bindings[method] = meta, bound, policy
        meta, bound, row = bindings[method]
        return (
            meta.model,
            meta.alias,
            partial(bound, defer_response=defer_response, cleanup=cleanup),
            row,
        )

    return build_websocket_jsonrpc_session_handler(
        router,
        realtime_broker=realtime_broker,
        resolve=resolve,
    )


def link_carrier(chains):
    """Only a managed carrier with the standard boundaries can own its outer reply."""
    handlers = chains.get("HANDLER", ())
    if (
        len(handlers) != 1
        or not getattr(handlers[0], "__tigrbl_carrier__", False)
        or not getattr(handlers[0], "__tigrbl_session_entry__", False)
    ):
        return None
    from tigrbl_atoms.atoms.ingress import ctx_init, transport_extract, input_prepare
    from tigrbl_atoms.atoms.dispatch import (
        binding_match,
        binding_parse,
        input_normalize,
        op_resolve,
    )
    from tigrbl_atoms.atoms.egress import (
        http_finalize,
        to_transport_response,
        asgi_send,
        result_normalize,
        out_dump,
        envelope_apply,
        headers_apply,
    )
    from tigrbl_atoms.atoms.transport import sink_bind
    from tigrbl_atoms.atoms.sys import phase_db

    expected = {
        "INGRESS_BEGIN": (ctx_init,),
        "INGRESS_PARSE": (transport_extract, sink_bind, input_prepare),
        "INGRESS_DISPATCH": (binding_match, binding_parse, input_normalize, op_resolve),
        "EGRESS_SHAPE": (result_normalize, out_dump, envelope_apply, headers_apply),
        "EGRESS_FINALIZE": (http_finalize, to_transport_response, asgi_send),
    }
    for phase, steps in chains.items():
        if phase == "HANDLER":
            continue
        runs = []
        for step in steps:
            run = getattr(step, "__tigrbl_direct_run", None)
            if not getattr(step, "__tigrbl_catalog_origin__", None) or run is None:
                return None
            if run is not phase_db.run:
                runs.append(run)
        if tuple(runs) != tuple(module._run for module in expected.get(phase, ())):
            return None
    if not expected.keys() <= chains.keys():
        return None
    handler = handlers[0]

    async def enter(ctx):
        # Route selection, negotiation and error routing stay in their owners.
        # Each RPC invocation runs its own schema, DB and response atoms.
        ctx.phase = "INGRESS_BEGIN"
        ctx_init._run(None, ctx)
        ctx.phase = "INGRESS_PARSE"
        await transport_extract._run(None, ctx)
        sink_bind._run(None, ctx)
        input_prepare._run(None, ctx)
        ctx.phase = "HANDLER"
        await handler(ctx)

    enter.__tigrbl_carrier__ = True
    return enter
