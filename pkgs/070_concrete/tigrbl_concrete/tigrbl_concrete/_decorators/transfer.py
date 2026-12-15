"""Lower byte operations to the existing native stream bindings."""
from tigrbl_core._spec import OpSpec, TransferSpec, WsBindingSpec, WebTransportBindingSpec
from tigrbl_core._spec.framing import BytesFramingSpec, RecordSpec, StreamRecordFramingSpec
from tigrbl_core._spec.serialization import BytesCodecSpec


def persistent_transfer(path, direction, handler, *, carriers, policy=None, alias=None):
    policy = policy or TransferSpec()
    bindings = []
    if "ws" in carriers:
        bindings.append(WsBindingSpec(path=path, lifetime="stream", framing=BytesFramingSpec(),
                                     subprotocols=("tigrbl.bytes.v1",)))
    if "webtransport" in carriers:
        bindings.append(WebTransportBindingSpec(
            path=path, profile="bidi_stream", lifetime="stream",
            record=RecordSpec(BytesCodecSpec(), StreamRecordFramingSpec(),max_record_bytes=policy.max_buffer_bytes),
        ))
    if not bindings or direction not in ("upload", "download") or policy.mode != "incremental":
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
            from tigrbl_ops_realtime.transfers import read_transfer
            from contextlib import aclosing

            async with aclosing(read_transfer(handler(ctx), policy)) as chunks:
                async for chunk in chunks:
                    await stream.send(chunk)

    return OpSpec(alias=alias or handler.__name__, target="custom", transfer=policy,
        persist="skip",tx_scope="none",expose_routes=False,expose_method=False,
        expose_rpc=False,exchange="bidirectional_stream",bindings=tuple(bindings),handler=handle)
