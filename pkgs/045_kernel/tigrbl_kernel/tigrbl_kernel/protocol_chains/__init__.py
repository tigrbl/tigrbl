from __future__ import annotations

__all__ = [
    "http_stream",
    "http_unary",
    "lifespan",
    "sse",
    "static_files",
    "websocket",
]


def bind_session_handler(
    transport, protocol, router, *, path, invoke, realtime_broker=None
):
    """Link a declared carrier to the operation executor before requests arrive."""
    if transport not in {"ws", "wss"} or protocol != "jsonrpc":
        raise ValueError(f"unsupported session binding {transport}/{protocol}")
    from .websocket import build_websocket_jsonrpc_session_handler
    from functools import partial

    def resolve(ctx, method, *, defer_response, cleanup):
        plan = ctx["kernel_plan"]
        bucket = plan.proto_indices.get(transport, {})
        methods = bucket.get("rpc_methods", {}).get(path, {})
        row = methods.get(method)
        if row is None:
            return None
        index = row["meta_index"]
        meta = plan.opmeta[index]
        return (
            meta.model,
            meta.alias,
            partial(
                invoke,
                router,
                meta,
                plan.phase_chains[index],
                defer_response=defer_response,
                cleanup=cleanup,
            ),
            row,
        )

    return build_websocket_jsonrpc_session_handler(
        router,
        realtime_broker=realtime_broker,
        resolve=resolve,
    )
