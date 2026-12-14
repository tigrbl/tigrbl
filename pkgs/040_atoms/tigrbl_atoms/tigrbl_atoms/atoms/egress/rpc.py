"""Build the application frame separately from the HTTP or stream response."""

from .._temp import _response_payload
from . import envelope_apply, out_dump, result_normalize
from .to_transport_response import _normalize_jsonrpc_transport_response


def frame(ctx):
    envelope = ctx.temp["hot_ctx"].route_rpc_envelope
    temp = ctx.temp
    egress = temp.setdefault("egress", {})
    error = temp.get("rpc_error")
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
    envelope_apply.publish_rpc(ctx, egress, envelope, payload, error)


def channel(ctx):
    """Publish a frame, including a distinct suppression state for notifications."""
    egress = ctx.temp["egress"]
    envelope = ctx.temp["hot_ctx"].route_rpc_envelope
    existing = egress.get("transport_response")
    if "id" not in envelope:
        payload = None
    elif isinstance(existing, dict):
        payload = _normalize_jsonrpc_transport_response(ctx, existing)["body"]
    else:
        payload = egress["enveloped"]
    egress["channel_payload"] = payload
