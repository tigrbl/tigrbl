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


def persistent_handler(direction, handler, policy):
    async def handle(ctx):
        stream = ctx.stream
        if direction == "upload":
            result = await handler(ctx)
            if not stream.ended or stream.buffered:
                raise ValueError("incomplete transfer")
            if result is not None:
                import json

                await stream.send(json.dumps(result).encode())
        else:
            async for _ in stream:
                raise ValueError("unexpected download body")
            from contextlib import aclosing

            from tigrbl_ops_realtime.transfers import read_transfer

            async with aclosing(read_transfer(handler(ctx), policy)) as chunks:
                async for chunk in chunks:
                    await stream.send(chunk)

    return handle


def http_handler(direction, handler, policy):
    from tigrbl_ops_realtime.transfers import read_transfer

    from .._concrete._streaming_response import StreamingResponse

    if direction == "upload":

        async def endpoint(ctx):
            result = await handler(ctx)
            if not ctx.stream.finished:
                raise ValueError("upload handler returned before EOF")
            return result
    else:

        class Download(StreamingResponse):
            buffer_response = policy.mode == "buffered"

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


def provider_handler(storage, table, target, policy):
    """Resolve the table capability once and use a fresh session for each object."""
    from contextlib import aclosing

    from tigrbl_ops_realtime.transfers import bind_transfer, write_transfer

    bound = bind_transfer(storage, table, target, policy)
    _, factory = storage.build()

    def key(ctx):
        params = ctx.get("path_params", {})
        return params.get("key") or params["item_id"]

    if target == "upload":

        async def upload(ctx):
            session = factory()
            try:
                return await write_transfer(ctx.stream, bound(session, key(ctx)))
            finally:
                await session.close()

        return upload

    async def download(ctx):
        session = factory()
        try:
            async with aclosing(
                bound(session, key(ctx), chunk_size=policy.chunk_size)
            ) as reader:
                async for chunk in reader:
                    yield chunk
        finally:
            await session.close()

    return download


def bind_transfer_ops(owner, op):
    """Select adapters once while mounting the declared operation."""
    from dataclasses import replace

    if not op.bindings:
        raise ValueError("app and router transfers require a path or explicit bindings")
    handler = op.handler
    if "transfer_storage" in op.extra:
        handler = provider_handler(
            op.extra["transfer_storage"], None, op.target, op.transfer
        )
    for binding in op.bindings:
        if isinstance(binding, HttpRestBindingSpec):
            endpoint = http_handler(op.target, handler, op.transfer)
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
            yield replace(
                op,
                alias=alias,
                bindings=(binding,),
                expose_method=False,
                handler=persistent_handler(op.target, handler, op.transfer),
            )
        else:
            raise ValueError("unsupported byte transfer binding")
