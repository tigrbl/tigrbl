"""Build the application frame separately from the HTTP or stream response."""

from .._temp import _response_payload
from . import headers_apply, out_dump, result_normalize
from ..ingress.envelopes import JSONRPC
from .to_transport_response import _normalize_jsonrpc_transport_response


def frame(ctx):
    hot = ctx.temp["hot_ctx"]
    temp = ctx.temp
    egress = temp.setdefault("egress", {})
    error = temp.get("frame_error", temp.get("rpc_error"))
    if isinstance(error, dict) or "result" in egress or "wire_payload" in egress:
        result_normalize._run(None, ctx)
        out_dump._run(None, ctx)
        payload = egress.get("wire_payload")
        if payload is None:
            payload = egress.get("result")
    else:
        value = getattr(ctx, "result", None)
        egress["result"] = value
        payload = _response_payload(ctx)
        if payload is None:
            payload = value
        if payload is not None:
            egress["wire_payload"] = payload
    frame = hot.application_frame
    request = (
        getattr(getattr(ctx, "gw_raw", None), "rpc", None) if frame is JSONRPC else None
    )
    # Read the current value after hooks, including an explicit gateway override.
    value = request if isinstance(request, dict) else hot.frame_value
    field = getattr(frame, "correlation_key", None)
    key = value.get(field) if field is not None and type(value) is dict else frame.correlation(value)
    egress["enveloped"] = (
        frame.error(error, key)
        if isinstance(error, dict)
        else frame.result(payload, key)
    )


def http_shape(ctx):
    frame(ctx)
    headers_apply._run(None, ctx)


def channel(ctx):
    """Publish a frame, including a distinct suppression state for notifications."""
    egress = ctx.temp["egress"]
    hot = ctx.temp["hot_ctx"]
    existing = egress.get("transport_response")
    # Noncanonical control records can reach delivery through the legacy
    # response adapter without taking the compiled mapping-input path.
    provider = getattr(hot, "application_frame", None)
    value = hot.frame_value if provider else hot.route_rpc_envelope
    provider = provider or JSONRPC
    if not provider.expects_reply(value):
        payload = None
    elif isinstance(existing, dict) and provider is JSONRPC:
        payload = _normalize_jsonrpc_transport_response(ctx, existing)["body"]
    else:
        payload = egress["enveloped"]
    egress["channel_payload"] = payload


def lowering(call):
    """Fuse value framing and default headers, preserving staged output overrides."""
    if call is not http_shape:
        raise ValueError("unknown application atom")
    return (
        """
temp = ctx.temp
out = temp.setdefault('egress', {})
if ('result' not in out and 'wire_payload' not in out and temp.get('rpc_error') is None and temp.get('frame_error') is None
        and attr(attr(ctx, 'gw_raw', None), 'rpc', None) is None):
    hot = temp['hot_ctx']
    provider = hot.application_frame
    out['result'] = result = attr(ctx, 'result', None)
    payload = response_payload(ctx)
    if payload is None:
        payload = result
    if payload is not None:
        out['wire_payload'] = payload
    field = attr(provider, 'correlation_key', None)
    value = hot.frame_value
    key = value.get(field) if field is not None and typ(value) is mapping else provider.correlation(value)
    out['enveloped'] = provider.result(payload, key)
    if (typ(out['enveloped']) is mapping and out.get('headers') is None
            and attr(ctx, 'response_headers', None) is None):
        out['headers'] = ctx.response_headers = {'content-type': 'application/json'}
    else:
        apply_headers(None, ctx)
else:
    shape_application(ctx)
""",
        dict(
            attr=getattr,
            typ=type,
            mapping=dict,
            response_payload=_response_payload,
            apply_headers=headers_apply._run,
            shape_application=http_shape,
        ),
    )
