"""Response eligibility shared by traced and fused operation chains."""

from . import negotiate, render, template, error_to_transport

STEPS = (negotiate._run, render._run, template._run, error_to_transport._run)


def prepare_negotiation(ctx, resp):
    hints = getattr(resp, "hints", None)
    if getattr(hints, "media_type", None):
        return False
    # Decoded RPCs return a value. Retain explicit media and template policy.
    if (
        getattr(resp, "template", None) is not None
        or getattr(resp, "default_media", None) is not None
        or needs_render(ctx)
    ):
        return True
    if hints is not None:
        if getattr(ctx.request, "headers", {}).get("accept", "*/*") != "*/*":
            return True
        hints.media_type = "application/json"
    return False


def needs_render(ctx):
    envelope = getattr(ctx, "get", lambda key: None)("jsonrpc")
    return not (isinstance(envelope, dict) and envelope.get("jsonrpc") == "2.0")


def bind_guard(fn, call):
    """Test live response state outside the traced call, after any user hooks."""
    if fn is error_to_transport._run:

        async def maybe_error(obj, ctx):
            if getattr(ctx, "error", None) is not None:
                await call(obj, ctx)

        return maybe_error
    if fn is template._run:

        async def maybe_template(obj, ctx):
            if getattr(getattr(ctx, "response", None), "template", None):
                await call(obj, ctx)

        return maybe_template
    if fn is negotiate._run:

        def maybe_negotiate(obj, ctx):
            resp = getattr(ctx, "response", None)
            if (
                resp is not None
                and getattr(ctx, "request", None) is not None
                and prepare_negotiation(ctx, resp)
            ):
                return call(obj, ctx)

        return maybe_negotiate
    if fn is render._run:

        def maybe_render(obj, ctx):
            if getattr(ctx, "response", None) is not None and needs_render(ctx):
                return call(obj, ctx)

        return maybe_render
    return call


async def publish(ctx):
    # Without a request the first three atoms cannot render a response.
    if (
        getattr(ctx, "response", None) is not None
        and getattr(ctx, "request", None) is not None
    ):
        if prepare_negotiation(ctx, ctx.response):
            negotiate._run(None, ctx)
        if needs_render(ctx):
            render._run(None, ctx)
        if getattr(ctx.response, "template", None):
            await template._run(None, ctx)
    if getattr(ctx, "error", None) is not None:
        await error_to_transport._run(None, ctx)
