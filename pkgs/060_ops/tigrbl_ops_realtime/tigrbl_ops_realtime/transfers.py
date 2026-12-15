"""Transfer operations. The provider owns staging and the caller owns the session."""

from contextlib import aclosing


async def write_transfer(source, writer):
    """Pull only when the previous write has finished. EOF authorizes publication."""
    try:
        async for chunk in source:
            await writer.write(chunk)
        return await writer.finish()
    except BaseException:
        await writer.abort()
        raise


async def read_transfer(reader, policy):
    """Forward one bounded provider chunk at a time and close on early termination."""
    total = 0
    async with aclosing(reader):
        async for chunk in reader:
            if not isinstance(chunk, bytes) or len(chunk) > policy.max_buffer_bytes:
                raise ValueError("invalid provider chunk")
            total += len(chunk)
            if (
                policy.max_transfer_bytes is not None
                and total > policy.max_transfer_bytes
            ):
                raise ValueError("download exceeds transfer limit")
            yield chunk


def bind_transfer(engine_spec, table, target, policy):
    """Link a provider once for a static binding, before consuming any input."""
    from tigrbl_core._spec.engine_op_capabilities import require_engine_operation

    return require_engine_operation(
        engine_spec.operation_bindings(table=table), policy.requirement(target)
    )
