"""Project execution outcomes onto the selected ASGI binding."""

from .. import asgi
from ...ingress.jsonrpc_batch import error_payload


async def unmatched(env):
    send, _ = asgi.channel_senders()
    await send(env, 404, {"detail": "No runtime operation matched request."})


async def failure(
    env, ctx, status_code, detail, *, headers=None, sanitize_detail=False
):
    if ctx.get("_record_stream") is not None or ctx.temp.get("_long_lived"):
        # Stream errors must never emit an HTTP response on the carrier.
        raise RuntimeError("stream operation failed")
    payload = error_payload(ctx, status_code, detail, sanitize_detail=sanitize_detail)
    send, emit = asgi.channel_senders()
    hot = ctx.temp.get("hot_ctx")
    if getattr(hot, "scope_type", None) == "webtransport" and payload is not None:
        envelope = hot.route_rpc_envelope
        ctx.temp.setdefault("egress", {})["channel_payload"] = (
            None if isinstance(envelope, dict) and "id" not in envelope else payload
        )
        await emit(env, ctx)
        return
    await send(
        env,
        200 if payload is not None else status_code,
        payload or {"detail": detail},
        headers=headers,
    )


async def success(env, ctx, serialize):
    send, emit = asgi.channel_senders()
    if ctx.temp.get("_tigrbl_hot_direct_create") is True:
        status = int(getattr(ctx, "status_code", 201) or 201)
        await send(env, status, serialize(getattr(ctx, "result", None)))
        return
    await emit(env, ctx)
