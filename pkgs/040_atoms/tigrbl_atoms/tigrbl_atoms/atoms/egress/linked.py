"""Link adjacent builtins without crossing user steps or phase boundaries."""

from .._temp import _response_payload
from . import (
    result_normalize,
    out_dump,
    envelope_apply,
    headers_apply,
    http_finalize,
    to_transport_response,
)

SHAPE = (
    result_normalize._run,
    out_dump._run,
    envelope_apply._run,
    headers_apply._run,
)
FINALIZE = (http_finalize._run, to_transport_response._run)


def shape(ctx):
    temp = ctx.temp
    egress = temp.setdefault("egress", {})
    result = getattr(ctx, "result", None)
    route = temp.get("route")
    rpc = route.get("rpc_envelope") if isinstance(route, dict) else None
    if (
        type(rpc) is dict
        and rpc.get("jsonrpc") == "2.0"
        and result is not None
        and not isinstance(temp.get("rpc_error"), dict)
        and "result" not in egress
        and "wire_payload" not in egress
        and getattr(ctx, "response_headers", None) is None
        and egress.get("headers") is None
    ):
        payload = _response_payload(ctx)
        egress["result"] = result
        wire = result if payload is None else payload
        egress["wire_payload"] = wire
        envelope_apply.publish_rpc(ctx, egress, rpc, wire)
        headers = {"content-type": "application/json"}
        egress["headers"] = headers
        ctx.response_headers = headers
        return
    for step in SHAPE:
        step(None, ctx)


def finalize(ctx):
    temp = ctx.temp
    route = temp.get("route")
    rpc = route.get("rpc_envelope") if isinstance(route, dict) else None
    egress = temp.setdefault("egress", {})
    body = egress.get("enveloped")
    headers = egress.get("headers")
    if (
        type(rpc) is dict
        and rpc.get("jsonrpc") == "2.0"
        and "id" in rpc
        and type(body) is dict
        and body.get("jsonrpc") == "2.0"
        and type(headers) is dict
        and not isinstance(egress.get("transport_response"), dict)
    ):
        http_finalize._run(None, ctx)
        response = {"status_code": 200, "headers": headers.copy(), "body": body}
        egress["transport_response"] = response
        ctx.transport_response = response
        return
    for step in FINALIZE:
        step(None, ctx)
