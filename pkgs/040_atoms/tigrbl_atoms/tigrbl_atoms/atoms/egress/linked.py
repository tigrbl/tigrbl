"""Link adjacent builtins without crossing user steps or phase boundaries."""

from tigrbl_typing.gw.raw import GwRawEnvelope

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


def _plain_http(fields, temp):
    """Exclude gateway overrides, non-HTTP frames and alternate RPC mounts."""
    raw = fields.get("raw")
    if (
        type(raw) is not GwRawEnvelope
        or raw.kind != "asgi3"
        or fields.get("gw_raw") is not None
    ):
        return False
    hot = dict.get(temp, "hot_ctx")
    if (
        getattr(hot, "scope_type", None) != "http"
        or getattr(hot, "application_frame", None) is not None
    ):
        return False
    route = temp.get("route")
    if not isinstance(route, dict) or route.get("rpc_envelope") is not None:
        return False
    prefix = getattr(fields.get("app"), "jsonrpc_prefix", None)
    path = raw.scope.get("path")
    return not (
        isinstance(prefix, str)
        and isinstance(path, str)
        and path.rstrip("/") == prefix.rstrip("/")
    )


def shape_fields(ctx, fields, temp):
    out = temp.get("egress")
    if (
        not isinstance(out, dict)
        or type(result := dict.get(out, "result")) is not dict
        or dict.get(temp, "rpc_error") is not None
        or "wire_payload" in out
        or fields.get("response_payload") is not None
        or dict.get(temp, "response_payload") is not None
        or fields.get("response_headers") is not None
        or dict.get(out, "headers") is not None
        or dict.get(out, "envelope") is not None
        or dict.get(out, "response_kind") is not None
        or not _plain_http(fields, temp)
    ):
        return shape(ctx)
    out["wire_payload"] = out["enveloped"] = result
    out["headers"] = fields["response_headers"] = {"content-type": "application/json"}
    return True


def finalize_fields(ctx, fields, temp, plain=False):
    out = temp.get("egress")
    if (
        not isinstance(out, dict)
        or type(body := dict.get(out, "enveloped")) is not dict
        or type(headers := dict.get(out, "headers")) is not dict
        or type(status := dict.get(out, "status_code", fields.get("status_code"))) is not int
        or not status
        or out.get("transport_response") is not None
        or (not plain and not _plain_http(fields, temp))
    ):
        return finalize(ctx)
    out["status_code"] = fields["status_code"] = status
    # Preserve the namespace write-through to HotCtx and isolate mutable headers.
    out["transport_response"] = fields["transport_response"] = {
        "status_code": status,
        "headers": headers.copy(),
        "body": body,
    }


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
        if getattr(type(ctx), "_extension_fields_in_bag", False):
            payload = ctx.bag.get("response_payload")
            if payload is None:
                payload = temp.get("response_payload")
        else:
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
    if getattr(temp.get("hot_ctx"), "scope_type", None) == "webtransport":
        return to_transport_response._run(None,ctx)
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


# Only trusted built-ins supply source. No request or catalog strings enter code.
# Fall back to the complete atom on noncanonical states (including errors).
def lowering(call):
    if call is shape:
        return ("""
temp = ctx.temp
route = temp.get('route')
rpc = route.get('rpc_envelope') if is_map(route, mapping) else None
out = temp.get('egress')
if (typ(rpc) is mapping and rpc.get('jsonrpc') == '2.0'
        and is_map(out, mapping) and 'result' not in out and 'wire_payload' not in out
        and out.get('headers') is None and temp.get('rpc_error') is None
        and attr(ctx, 'response_headers', None) is None
        and (result := attr(ctx, 'result', None)) is not None):
    value = response_payload(ctx)
    out['result'] = result
    out['wire_payload'] = result if value is None else value
    publish_rpc(ctx, out, rpc, out['wire_payload'])
    out['headers'] = ctx.response_headers = {'content-type': 'application/json'}
else:
    shape_fallback(ctx)
""", dict(is_map=isinstance, typ=type, mapping=dict, attr=getattr, response_payload=_response_payload,
          publish_rpc=envelope_apply.publish_rpc, shape_fallback=shape))
    if call is finalize:
        return ("""
temp = ctx.temp
route = temp.get('route')
rpc = route.get('rpc_envelope') if is_map(route, mapping) else None
out = temp.get('egress')
if (typ(rpc) is mapping and rpc.get('jsonrpc') == '2.0' and 'id' in rpc
        and is_map(out, mapping) and typ(out.get('headers')) is mapping
        and typ(out.get('enveloped')) is mapping and out['enveloped'].get('jsonrpc') == '2.0'
        and attr(temp.get('hot_ctx'), 'scope_type', None) != 'webtransport'
        and out.get('transport_response') is None
        and typ(out.get('status_code', attr(ctx, 'status_code', None))) is integer):
    out['status_code'] = ctx.status_code = 200
    out['transport_response'] = ctx.transport_response = {
        'status_code': 200, 'headers': out['headers'].copy(), 'body': out['enveloped']}
else:
    finalize_fallback(ctx)
""", dict(is_map=isinstance, typ=type, mapping=dict, integer=int, attr=getattr, finalize_fallback=finalize))
    raise ValueError("unknown egress atom")
