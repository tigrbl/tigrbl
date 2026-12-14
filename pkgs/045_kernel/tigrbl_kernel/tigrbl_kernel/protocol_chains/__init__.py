from __future__ import annotations

__all__ = [
    "http_stream",
    "http_unary",
    "lifespan",
    "sse",
    "static_files",
    "websocket",
]


# Omission asks the adapter to acquire a session. Explicit None is DB-free.
_ACQUIRE = object()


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
    db=_ACQUIRE,
):
    """Execute the selected chain and keep its DB alive through completion."""
    import inspect
    from collections.abc import Mapping

    meta = plan.opmeta[index]
    if db is _ACQUIRE:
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

    seed = dict(
        ctx,
        payload=payload,
        target=meta.target,
        router=router,
        binding=index,
        opmeta_index=index,
    )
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
    transport,
    protocol,
    router,
    *,
    path,
    invoke,
    acquire,
    realtime_broker=None,
    record=None,
    text=True,
    selector_index=None,
):
    """Link a declared carrier to the operation executor before requests arrive."""
    if transport not in {"ws", "wss"}:
        raise ValueError(f"unsupported session binding {transport}/{protocol}")
    from .messages import bind_message_session
    from .. import trace

    if record is None:
        from ..application_protocol import message_preset

        record = message_preset(protocol)
        selector_index = "rpc_methods"
    elif selector_index is None:
        selector_index = "methods"
    resolve = bind_resolver(transport, path, selector_index, router, invoke, acquire)

    return bind_message_session(
        router,
        record=record,
        subprotocol=protocol,
        text=text,
        trace=trace,
        realtime_broker=realtime_broker,
        resolve=resolve,
    )


def bind_resolver(transport, path, selector_index, router, invoke, acquire, *, bound_targets=None):
    """Resolve only operations declared on the selected carrier mount."""
    from functools import partial

    def resolve(ctx, method, *, defer_response, cleanup):
        # A carrier owns one plan. Never cache record data or completion callbacks.
        bindings = bound_targets
        if bindings is None:
            bindings = ctx["temp"].setdefault("bound_operations", {})
        if method not in bindings:
            plan = ctx["kernel_plan"]
            bucket = plan.proto_indices.get(transport, {})
            methods = bucket.get(selector_index, {}).get(path, {})
            row = methods.get(method)
            if row is None:
                return None
            index = row["meta_index"]
            meta = plan.opmeta[index]
            link = ctx.get("link_operation")
            from ..packed_access import BoundOperation

            bind = ctx.get("bind_operation")
            linked = (
                bind(plan, index, link)
                if bind and link
                else BoundOperation.resolve(plan, index, link)
            )
            cache = getattr(plan, "_session_bindings", {})
            target = (transport, path, selector_index, method)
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

    return resolve


class _SessionContext(dict):
    """Session ingress atoms use both mapping and attribute access."""

    __setattr__ = dict.__setitem__

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def link_carrier(handler):
    """Link only session ingress. Application operations own their phases."""
    from tigrbl_atoms.atoms.ingress import ctx_init, transport_extract, input_prepare
    from tigrbl_atoms.atoms.transport import sink_bind

    async def enter(seed):
        ctx = _SessionContext(seed)
        if ctx.channel.path_params:
            ctx.temp["dispatch"]["path_params"] = dict(ctx.channel.path_params)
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

    return enter
