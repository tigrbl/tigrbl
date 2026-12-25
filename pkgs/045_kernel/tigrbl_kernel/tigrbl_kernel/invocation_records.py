"""Link declared selectors once and dispatch decoded records on any carrier."""

from contextlib import AsyncExitStack
from dataclasses import replace
from functools import partial

from tigrbl_framing import RecordPlan
from tigrbl_atoms._request import Request
from tigrbl_atoms.atoms.transport.asgi_channel import buffered_http_sender
from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.egress.asgi_send import finalize_transport_response
from tigrbl_core._spec.framing import WholeMessageFramingSpec

from . import trace
from .protocol_chains import bind_resolver
from .protocol_chains.messages import _dispatch_message


_DECODE_ERROR = object()


def _invalid_body(exc):
    return _DECODE_ERROR


def register(bucket, binding, index, meta, mount):
    """One record contract per mount. Only explicitly named operations are callable."""
    name = binding.invocation_selector
    if not isinstance(name, str) or not name.strip() or not binding.record:
        raise ValueError("invocation binding requires a selector and a record")
    if "{" in binding.path:
        raise ValueError("invocation mounts require exact paths")
    http = binding.proto in ("http.rest", "https.rest")
    if http:
        if not isinstance(binding.record.record_framing, WholeMessageFramingSpec):
            raise ValueError("HTTP invocation requires whole-message framing")
    elif binding.lifetime != "record":
        raise ValueError("invocation requires record lifetime")
    elif binding.proto == "webtransport" and binding.lane != "bidi_stream":
        raise ValueError("invocation requires a bidirectional stream")
    mounts = bucket.setdefault("invocations", {})
    methods = bucket.setdefault("methods", {}).setdefault(mount, {})
    if name in methods:
        raise ValueError(f"duplicate invocation selector {name} on {mount}")
    methods[name] = dict(
        meta_index=index,
        tx_scope=meta.tx_scope,
        ack_version=getattr(binding, "subscription_ack_version", 1),
    )
    if mount in mounts:
        previous = mounts[mount]["binding"]
        if replace(previous, invocation_selector=name) != binding:
            raise ValueError(f"conflicting invocation contracts on {mount}")
        return None
    if mount in bucket.get("exact", {}):
        raise ValueError(f"conflicting invocation route on {mount}")
    record = RecordPlan.link(binding.record, on_decode_error=_invalid_body)
    if record.application is None or record.application.invocation is None:
        raise ValueError("record requires an invocation frame")
    row = mounts[mount] = dict(binding=binding, plan=record, mount=mount)
    if http:
        row["http"] = _bind_http(record, mount.split(" ", 1)[0])
    return row


def _resolver(ctx, row):
    app = ctx["app"]
    cache = ctx["kernel_plan"]._session_bindings
    key = ("invocations", row["binding"].proto, row["mount"])
    entry = cache.get(key)
    link = ctx.get("link_operation")
    bind = ctx.get("bind_operation")
    if entry is None or entry[:3] != (id(app), link, bind):
        resolve = bind_resolver(
            row["binding"].proto,
            row["mount"],
            "methods",
            app,
            *app._tigrbl_invocation_services(),
            bound_targets={},
        )
        cache[key] = (id(app), link, bind, resolve)
        return resolve
    return entry[3]


async def dispatch(ctx, row, carrier, deliver, *, value, resolve=None):
    """Keep completion and cleanup per message, even on a persistent stream."""
    app = ctx["app"]
    record = row["plan"]
    frame = record.application.invocation
    completed = []
    async with AsyncExitStack() as cleanup:
        if value is _DECODE_ERROR:
            reply = frame.failure("decode")
        else:
            if resolve is None:
                resolve = _resolver(ctx, row)
            reply = await _dispatch_message(
                frame,
                app,
                value,
                trace=trace,
                session_ctx=ctx,
                carrier_name=carrier,
                message_identity=ctx["temp"]["identity"],
                resolve=partial(
                    resolve, defer_response=completed.append, cleanup=cleanup
                ),
            )
        for complete in completed:
            await complete()
        if reply is not None or carrier == "HTTP":
            await deliver(reply)


def http_mount(plan, scope):
    buckets = plan.proto_indices
    path = scope.get("path")
    key = f"{scope.get('method', '').upper()} {path}"
    if scope.get("scheme") == "https":
        secure = buckets.get("https.rest", {})
        if key in secure.get("exact", {}):
            return None
        row = secure.get("invocations", {}).get(key)
        if row is not None:
            return row
    return buckets.get("http.rest", {}).get("invocations", {}).get(key)


def bind_stream(impl, row, carrier):
    """Select once per connection. Each invocation mount exclusively owns its path."""
    link = getattr(impl, "link_operation", None)
    bind = getattr(getattr(impl, "selectors", None), "bound_operation", None)

    resolve = None

    async def execute(ctx, message=None):
        nonlocal resolve
        ctx["link_operation"] = link
        ctx["bind_operation"] = bind
        # WS prepares identity in its record loop. WT may split one chunk
        # into several records, each with its own invocation and attempt.
        if carrier == "WebTransport" and ctx["record"] is not _DECODE_ERROR:
            temp = ctx["temp"]
            temp["identity"] = invocation_identity(temp["identity"])
        if resolve is None and ctx["record"] is not _DECODE_ERROR:
            resolve = _resolver(ctx, row)
        await dispatch(
            ctx,
            row,
            carrier,
            ctx["_record_stream"].send,
            value=ctx["record"],
            resolve=resolve,
        )

    return execute


def _bind_http(plan, method):
    """Compile a whole-message ingress and fixed binary response per exact mount."""
    limit = plan.spec.max_record_bytes
    if getattr(plan.framing.capabilities, "stateless_messages", False):
        read = plan.bind_message_reader()
        write = plan.bind_writer()
    else:
        # Stateful boundaries belong to the individual request.
        def read(data):
            return plan.bind_message_reader()(data)

        write = plan.encode

    content_type = (b"content-type", b"application/octet-stream")
    send_body = method != "HEAD"

    async def receive(env, ctx):
        body = None
        status = 200
        value = _DECODE_ERROR
        while True:
            event = await env.receive()
            if event["type"] == "http.disconnect":
                return
            if event["type"] != "http.request":
                raise ValueError("expected HTTP request")
            chunk = event.get("body", b"")
            more = event.get("more_body", False)
            if body is None:
                if len(chunk) > limit:
                    status = 413
                    break
                if not more:
                    data = bytes(chunk)
                    break
                body = bytearray(chunk)
            else:
                if len(body) + len(chunk) > limit:
                    status = 413
                    break
                body.extend(chunk)
                if not more:
                    data = bytes(body)
                    break
        if status == 200:
            try:
                value = read(data)
            except ValueError:
                value = _DECODE_ERROR
            if value is _DECODE_ERROR:
                status = 400
            else:
                request = Request(env.scope, app=ctx["app"])
                request.body = data
                ctx["request"] = request

        return status, value

    async def respond(scope, send, correlation, completion, status, reply):
        code = 204 if status == 200 and reply is None else status
        try:
            data = write(reply) if reply is not None else b""
        except ValueError:
            if status == 200:
                raise
            # The error envelope itself may exceed a small record limit.
            data = b""
        if code == 200 and send_body:
            headers = [
                content_type,
                (b"content-length", str(len(data)).encode("ascii")),
            ]
        else:
            headers, data = finalize_transport_response(
                scope, code, [content_type], data
            )
        if correlation is not None:
            headers.append(correlation)
        try:
            await send({"type": "http.response.start", "status": code, "headers": headers})
            if completion is not None:
                completion.status = code
            await send({"type": "http.response.body", "body": data, "more_body": False})
        except BaseException:
            if completion is not None:
                completion.failed = True
            raise
        if completion is not None:
            completion.body_sent = completion.emitted = True

    return receive, respond


async def http_record(env, ctx, row, impl, completion):
    receive, respond = row["http"]
    result = await receive(env, ctx)
    if result is None:
        return
    status, value = result
    if value is not _DECODE_ERROR:
        temp = ctx["temp"]
        temp["identity"] = invocation_identity(temp["identity"])
    ctx["link_operation"] = getattr(impl, "link_operation", None)
    ctx["bind_operation"] = getattr(
        getattr(impl, "selectors", None), "bound_operation", None
    )
    send, correlation = buffered_http_sender(env.send)
    deliver = partial(respond, env.scope, send, correlation, completion, status)
    await dispatch(ctx, row, "HTTP", deliver, value=value)
