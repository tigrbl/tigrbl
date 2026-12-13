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

            linked = BoundOperation.resolve(plan,index,link)
            table = getattr(meta.model, "__table__", None)
            columns = tuple(table.primary_key.columns) if table is not None else ()
            key = columns[0].name if len(columns) == 1 else None
            bound = partial(
                _invoke_selected, invoke, acquire, router, plan, index, linked, key
            )
            bindings[method] = meta, bound, dict(
                row, requires_db=getattr(meta, "requires_db", None)
            )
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
