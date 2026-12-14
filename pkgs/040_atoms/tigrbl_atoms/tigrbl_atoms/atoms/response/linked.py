"""Contiguous response atoms for untraced operation chains."""

from . import negotiate, render, template, error_to_transport

STEPS = (negotiate._run, render._run, template._run, error_to_transport._run)


async def publish(ctx):
    # Without a request the first three atoms cannot render a response.
    if (
        getattr(ctx, "response", None) is not None
        and getattr(ctx, "request", None) is not None
    ):
        negotiate._run(None, ctx)
        render._run(None, ctx)
        await template._run(None, ctx)
    if getattr(ctx, "error", None) is not None:
        await error_to_transport._run(None, ctx)
