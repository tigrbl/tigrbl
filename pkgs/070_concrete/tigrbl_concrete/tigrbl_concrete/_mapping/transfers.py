"""Lower byte operations to the existing native stream bindings."""

from tigrbl_core._spec import (
    HttpRestBindingSpec,
    WebTransportBindingSpec,
    WsBindingSpec,
)
from tigrbl_core._spec.framing import (
    BytesFramingSpec,
    RecordSpec,
    StreamRecordFramingSpec,
)
from tigrbl_core._spec.serialization import BytesCodecSpec


def transfer_bindings(target, path, carriers, method, policy):
    carriers = ("http",) if carriers is None else carriers
    if not carriers or set(carriers) - {"http", "ws", "webtransport"}:
        raise ValueError("expected HTTP, WS or WebTransport carriers")
    if method and "http" not in carriers:
        raise ValueError("method applies only to HTTP")
    bindings = []
    if "http" in carriers:
        verb = method or ("POST" if target == "upload" else "GET")
        bindings.append(
            HttpRestBindingSpec(proto="http.rest", methods=(verb,), path=path)
        )
    if "ws" in carriers:
        bindings.append(
            WsBindingSpec(
                path=path,
                lifetime="stream",
                framing=BytesFramingSpec(),
                subprotocols=("tigrbl.bytes.v1",),
            )
        )
    if "webtransport" in carriers:
        bindings.append(
            WebTransportBindingSpec(
                path=path,
                profile="bidi_stream",
                lifetime="stream",
                record=RecordSpec(
                    BytesCodecSpec(),
                    StreamRecordFramingSpec(),
                    max_record_bytes=policy.max_buffer_bytes,
                ),
            )
        )
    return tuple(bindings)


async def _send_receipt(ctx):
    import json

    result = ctx.temp.pop("transfer_receipt", None)
    if result is not None:
        await ctx.stream.send(json.dumps(result).encode())


def persistent_handler(direction, handler, policy, deferred=False):
    async def handle(ctx):
        stream = ctx.stream
        if direction == "upload":
            result = await handler(ctx)
            if not stream.ended or stream.buffered:
                raise ValueError("incomplete transfer")
            if deferred:
                ctx.temp["transfer_receipt"] = result
            elif result is not None:
                import json

                await stream.send(json.dumps(result).encode())
        else:
            async for _ in stream:
                raise ValueError("unexpected download body")
            from contextlib import aclosing

            from tigrbl_ops_realtime.transfers import read_transfer

            if deferred and policy.mode == "buffered":
                data = await handler(ctx)
                if getattr(stream, "borrowed_output", False) and len(data) > policy.chunk_size:
                    data = memoryview(data)
                for offset in range(0, len(data), policy.chunk_size):
                    await stream.send(data[offset : offset + policy.chunk_size])
                return
            async with aclosing(read_transfer(handler(ctx), policy)) as chunks:
                async for chunk in chunks:
                    await stream.send(chunk)

    return handle


def http_handler(direction, handler, policy, managed=False):
    from tigrbl_ops_realtime.transfers import read_transfer

    from .._concrete._streaming_response import StreamingResponse

    if direction == "upload":

        async def endpoint(ctx):
            result = await handler(ctx)
            if not ctx.stream.finished:
                raise ValueError("upload handler returned before EOF")
            return result
    elif managed and policy.mode == "buffered":
        from .._concrete._response import Response

        async def endpoint(ctx):
            return Response(
                content=await handler(ctx), media_type="application/octet-stream"
            )
    else:

        class Download(StreamingResponse):
            buffer_response = not managed and policy.mode == "buffered"

            @property
            def body_iterator(self):
                return self._content

        if Download.buffer_response:
            from .._concrete._response import Response

            async def endpoint(ctx):
                if "tigr.http.response.buffer" not in ctx.raw.scope.get(
                    "extensions", {}
                ):
                    return Response(
                        status_code=501, content=b"Response buffering unavailable"
                    )
                return Download(read_transfer(handler(ctx), policy))
        else:

            async def endpoint(ctx):
                return Download(read_transfer(handler(ctx), policy))

    endpoint.__name__ = getattr(handler, "__name__", direction)
    endpoint.__tigrbl_transfer__ = policy
    return endpoint


def provider_handler(op, model, table=None, owner=None):
    """Link the capability once. The operation lifecycle owns the session."""
    from inspect import isawaitable

    from tigrbl_ops_realtime.transfers import bind_transfer, write_transfer

    from .._concrete.engine_resolver import resolve_provider

    provider = resolve_provider(router=owner, model=model, op_alias=op.alias)
    if provider is None:
        raise ValueError("a transfer requires a handler or a bound engine")
    policy = op.transfer
    bound = bind_transfer(provider.spec, table, op.target, policy)

    def key(ctx):
        params = ctx.get("path_params", {})
        return params.get("key") or params["item_id"]

    if policy.mode == "buffered":
        limit = policy.max_buffer_bytes
        if policy.max_transfer_bytes is not None:
            limit = min(limit, policy.max_transfer_bytes)
        if op.target == "upload":

            from io import BytesIO

            async def store(ctx):
                data = BytesIO()
                async for chunk in ctx.stream:
                    if data.tell() + len(chunk) > limit:
                        raise ValueError("upload exceeds buffer limit")
                    data.write(chunk)
                result = bound(ctx._raw_db, key(ctx), data.getvalue())
                if isawaitable(result):
                    await result
                return {"size": data.tell()}

            return store

        from inspect import signature
        from functools import partial

        if "max_bytes" in signature(bound).parameters:
            bound = partial(bound, max_bytes=limit)

        async def load(ctx):
            data = bound(ctx._raw_db, key(ctx))
            if isawaitable(data):
                data = await data
            if not isinstance(data, bytes) or len(data) > limit:
                raise ValueError("invalid or oversized buffered download")
            return data

        return load

    if op.target == "upload":

        async def upload(ctx):
            return await write_transfer(ctx.stream, bound(ctx._raw_db, key(ctx)))

        return upload

    # Bind once. Third-party readers keep their existing chunk-only contract.
    from inspect import signature
    from functools import partial

    try:
        parameters = signature(bound).parameters
    except (ValueError, TypeError):
        parameters = {}
    if "max_buffer_bytes" in parameters:
        bound = partial(bound, max_buffer_bytes=policy.max_buffer_bytes)

    def download(ctx):
        return bound(ctx._raw_db, key(ctx), chunk_size=policy.chunk_size)

    return download


def bind_transfer_ops(owner, op):
    """Select adapters once while mounting the declared operation."""
    from dataclasses import replace

    if not op.bindings:
        raise ValueError("app and router transfers require a path or explicit bindings")
    from .._concrete._route import ensure_route_ops_model
    from .._concrete.engine_resolver import register_declared_engine

    handler = op.handler
    if handler is None:
        model = ensure_route_ops_model(owner)
        register_declared_engine(model, op)
        handler = provider_handler(op, model, owner=owner)
    for binding in op.bindings:
        if isinstance(binding, HttpRestBindingSpec):
            endpoint = http_handler(op.target, handler, op.transfer, op.handler is None)
            endpoint.__tigrbl_transfer_op__ = replace(op, bindings=(binding,))
            owner.add_route(
                binding.path,
                endpoint,
                methods=binding.methods,
                tigrbl_alias=op.alias,
                tigrbl_binding=binding,
                tigrbl_exchange=op.exchange,
                tigrbl_tx_scope=op.tx_scope,
                tags=op.tags,
                status_code=op.status_code,
            )
        elif isinstance(binding, (WsBindingSpec, WebTransportBindingSpec)):
            alias = op.alias if len(op.bindings) == 1 else f"{op.alias}_{binding.proto}"
            deferred = op.requires_db
            hooks = op.hooks
            if deferred and op.target == "upload":
                from tigrbl_core._spec.hook_spec import HookSpec

                hooks = (*hooks, HookSpec(phase="POST_COMMIT", fn=_send_receipt))
            yield replace(
                op,
                hooks=hooks,
                alias=alias,
                bindings=(binding,),
                expose_method=False,
                handler=persistent_handler(op.target, handler, op.transfer, deferred),
            )
        else:
            raise ValueError("unsupported byte transfer binding")
