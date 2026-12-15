"""Lower byte operations to the existing native stream bindings."""

from tigrbl_core._spec import (
    OpSpec,
    TransferSpec,
    WebTransportBindingSpec,
    WsBindingSpec,
)
from tigrbl_core._spec.framing import (
    BytesFramingSpec,
    RecordSpec,
    StreamRecordFramingSpec,
)
from tigrbl_core._spec.serialization import BytesCodecSpec


def persistent_transfer(path, direction, handler, *, carriers, policy=None, alias=None):
    policy = policy or TransferSpec()
    bindings = []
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
    if (
        not bindings
        or direction not in ("upload", "download")
        or policy.mode != "incremental"
    ):
        raise ValueError("invalid persistent transfer")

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

    return OpSpec(
        alias=alias or handler.__name__,
        target="custom",
        transfer=policy,
        persist="skip",
        tx_scope="none",
        expose_routes=False,
        expose_method=False,
        expose_rpc=False,
        exchange="bidirectional_stream",
        bindings=tuple(bindings),
        handler=handle,
    )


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
                if "tigr.http.response.buffer" not in ctx.raw.scope.get("extensions", {}):
                    return Response(status_code=501, content=b"Response buffering unavailable")
                return Download(read_transfer(handler(ctx), policy))
        else:
            async def endpoint(ctx):
                return Download(read_transfer(handler(ctx), policy))

    endpoint.__name__ = handler.__name__
    endpoint.__tigrbl_transfer__ = policy
    return endpoint


def transfer_route(
    owner, path, direction, *, carriers=("http",), transfer=None, method=None, **kwargs
):
    from .._mapping.bound_ops import lower_declared_ops

    policy = transfer or TransferSpec()
    if not carriers or set(carriers) - {"http", "ws", "webtransport"}:
        raise ValueError("expected HTTP, WS or WebTransport carriers")
    if policy.mode == "buffered" and (direction != "download" or set(carriers) != {"http"}):
        raise ValueError("response buffering requires an HTTP-only download")
    persistent = set(carriers) - {"http"}
    if persistent and method and "http" not in carriers:
        raise ValueError("method applies only to HTTP")
    if persistent and kwargs:
        raise ValueError(
            "HTTP-only route options cannot be applied to persistent bindings"
        )

    def decorate(handler):
        if "http" in carriers:
            verb = method or ("POST" if direction == "upload" else "GET")
            owner.add_route(
                path,
                http_handler(direction, handler, policy),
                methods=[verb],
                tigrbl_exchange="client_stream"
                if direction == "upload"
                else "server_stream",
                tigrbl_tx_scope="none",
                **kwargs,
            )
        for carrier in sorted(persistent):
            op = persistent_transfer(
                path,
                direction,
                handler,
                carriers=(carrier,),
                policy=policy,
                alias=handler.__name__ + "_" + carrier,
            )
            owner.ops = (*owner.ops, op)
            if hasattr(owner, "_lower_declared_app_ops"):
                lower_declared_ops(owner, (op,))
                owner._bump_runtime_plan_revision()
        return handler

    return decorate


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


def transfer_op(
    target,
    alias,
    *,
    transfer,
    handler=None,
    storage=None,
    path_suffix="/content",
    **kwargs,
):
    from .._concrete._op import Op

    if (storage is None) == (handler is None):
        raise ValueError("provide one transfer handler or storage engine")
    if transfer.mode != "incremental":
        raise ValueError("use ordinary upload/download for buffered operations")
    return Op(
        alias=alias,
        target=target,
        transfer=transfer,
        arity="member",
        handler=http_handler(target, handler, transfer) if handler else None,
        expose_rpc=False,
        persist="skip",
        tx_scope="none",
        requires_db=False,
        path_suffix=path_suffix,
        extra={"transfer_storage": storage} if storage else {},
        **kwargs,
    )
