import asyncio
from tigrbl_atoms.atoms.ingress import route as ingress_route
import json
from types import SimpleNamespace

import pytest

from tigrbl import Depends, Request, Response, StreamingResponse, TigrblApp


async def _call(app, path, sent):
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app(
        {"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""},
        receive,
        send,
    )


def _assert_response(sent, status, body):
    starts = [event for event in sent if event["type"] == "http.response.start"]
    bodies = [event for event in sent if event["type"] == "http.response.body"]
    assert len(starts) == 1 and sent[0] is starts[0]
    assert starts[0]["status"] == status
    assert [event for event in bodies if not event.get("more_body")] == [sent[-1]]
    assert b"".join(event["body"] for event in bodies) == body
    return starts[0]["headers"]


@pytest.mark.asyncio
@pytest.mark.parametrize("template", [False, True], ids=["exact", "templated"])
@pytest.mark.parametrize("async_handler", [False, True], ids=["sync", "async"])
async def test_compiled_handler_keeps_argument_and_operation_parity(
    monkeypatch, template, async_handler
):
    app = TigrblApp()
    calls = []
    path = "/items/one"

    def read_model(context):
        return context.model

    def handle(request, ctx, item="default"):
        assert isinstance(request, Request)
        calls.append((read_model(ctx), ctx.op, item, request.path, dict(request.path_params)))
        return {"item": item}

    async def async_handle(request, ctx, item="default"):
        return handle(request, ctx, item)

    app.add_route(
        "/items/{item}" if template else path,
        async_handle if async_handler else handle,
        name="show_item",
        methods=("GET",),
    )
    executor = app.runtime.executors["packed"]
    exact = ingress_route.prime_exact_route_program
    selections = []

    def select_exact(*args):
        result = exact(*args)
        selections.append(result)
        return result

    probes = []
    probe = executor._probe_ingress_for_program

    async def record_probe(*args):
        result = await probe(*args)
        probes.append(result)
        return result

    monkeypatch.setattr(ingress_route, "prime_exact_route_program", select_exact)
    monkeypatch.setattr(executor, "_probe_ingress_for_program", record_probe)
    sent = []
    await _call(app, path, sent)
    assert len(calls) == 1
    assert len(selections) == 1
    if template:
        assert selections[0] < 0
        assert len(probes) == 1 and probes[0] >= 0
    else:
        assert selections[0] >= 0
        assert not probes

    program_id = probes[0] if template else selections[0]
    model, alias, item, request_path, params = calls[0]
    plan, _ = app.runtime.compile(app)
    meta = plan.opmeta[program_id]
    assert (model, alias) == (meta.model, meta.alias)
    assert item == ("one" if template else "default")
    assert request_path == path
    assert params == ({"item": "one"} if template else {})
    assert json.loads(sent[-1]["body"]) == {"item": item}
    _assert_response(sent, 200, sent[-1]["body"])

    # Force a fallback for the same operation and compare the complete binding.
    monkeypatch.setattr(ingress_route, "prime_exact_route_program", lambda *args: -1)
    fallback = []
    await _call(app, path, fallback)
    assert probes[-1] == program_id
    assert len(calls) == 2 and calls[1] == calls[0]
    assert json.loads(fallback[-1]["body"]) == {"item": item}
    _assert_response(fallback, 200, fallback[-1]["body"])


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "handler-error", "acquisition-error", "cancel"])
async def test_compiled_dependencies_teardown_in_reverse_order(outcome):
    app = TigrblApp()
    events = []
    entered = asyncio.Event()

    def original():
        pytest.fail("dependency override was bypassed")

    def override():
        events.append("sync-enter")
        try:
            yield "sync"
        finally:
            events.append("sync-exit")

    async def second():
        events.append("async-enter")
        try:
            if outcome == "acquisition-error":
                raise RuntimeError("broken dependency")
            yield "async"
        finally:
            events.append("async-exit")

    @app.get("/dependencies")
    async def handle(first=Depends(original), last=Depends(second)):
        assert (first, last) == ("sync", "async")
        events.append("handler")
        if outcome == "handler-error":
            raise RuntimeError("broken handler")
        if outcome == "cancel":
            entered.set()
            await asyncio.Future()
        return {"ok": True}

    app.runtime.compile(app)
    app.dependency_overrides = {original: override}
    sent = []
    if outcome == "cancel":
        task = asyncio.create_task(_call(app, "/dependencies", sent))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert sent == []
    else:
        await _call(app, "/dependencies", sent)
        assert sent[0]["status"] == (200 if outcome == "success" else 500), sent
    handler_events = [] if outcome == "acquisition-error" else ["handler"]
    assert events == ["sync-enter", "async-enter", *handler_events, "async-exit", "sync-exit"]


@pytest.mark.asyncio
@pytest.mark.parametrize("concrete", [True, False], ids=["concrete", "response-like"])
async def test_compiled_handler_emits_plain_and_response_like_results(concrete):
    app = TigrblApp()

    @app.get("/plain", status_code=201)
    def plain():
        return {"ok": True}

    @app.get("/response")
    async def response():
        if concrete:
            return Response(status_code=202, headers={"x-marker": "one"}, body=b"raw")
        return SimpleNamespace(
            status_code=202,
            raw_headers=[(b"x-marker", b"one"), (b"x-marker", b"two")],
            body=b"raw",
        )

    sent = []
    await _call(app, "/plain", sent)
    assert json.loads(sent[-1]["body"]) == {"ok": True}
    _assert_response(sent, 201, sent[-1]["body"])

    sent = []
    await _call(app, "/response", sent)
    headers = _assert_response(sent, 202, b"raw")
    expected = [b"one"] if concrete else [b"one", b"two"]
    assert [value for name, value in headers if name == b"x-marker"] == expected


@pytest.mark.asyncio
async def test_compiled_handler_streams_before_the_producer_finishes():
    app = TigrblApp()
    first_sent = asyncio.Event()
    resume = asyncio.Event()

    async def content():
        yield b"one"
        await resume.wait()
        yield b"two"

    @app.get("/stream")
    async def stream():
        return StreamingResponse(content(), status_code=202, headers={"x-marker": "stream"})

    class ObservedEvents(list):
        def append(self, event):
            super().append(event)
            if event.get("body") == b"one":
                first_sent.set()

    sent = ObservedEvents()
    task = asyncio.create_task(_call(app, "/stream", sent))
    try:
        await asyncio.wait_for(first_sent.wait(), timeout=3)
        assert not task.done()
        assert sent[-1]["more_body"] is True
    finally:
        resume.set()
        await asyncio.wait_for(task, timeout=3)
    headers = _assert_response(sent, 202, b"onetwo")
    assert (b"x-marker", b"stream") in headers
    assert [event["body"] for event in sent if event.get("more_body")] == [b"one", b"two"]


@pytest.mark.asyncio
@pytest.mark.parametrize("template", [False, True])
@pytest.mark.parametrize("body", [b'{"ok":true}', b"null", b"[1,2]", b"{"])
async def test_compiled_handler_uses_one_request_and_one_json_decode(
    monkeypatch, template, body
):
    from tigrbl_atoms.atoms.ingress import transport_extract
    from tigrbl_runtime.executors.packed import hot_access

    app = TigrblApp()
    observed = []
    decoded = []
    loads = json.loads
    original = Request.__init__
    created = []

    def count_request(self, *args, **kwargs):
        created.append(self)
        original(self, *args, **kwargs)

    def count_decode(data, *args, **kwargs):
        if data in (body, body.decode()):
            decoded.append(data)
        return loads(data, *args, **kwargs)

    async def echo(request: Request):
        assert request.query["tag"] == ["a", "b"]
        assert request.headers["x-test"] == "value"
        assert request.path_params == ({"key": "one"} if template else {})
        assert request.body == body
        observed.append(request)
        try:
            value = await request.json()
        except json.JSONDecodeError:
            return {"invalid": True}
        assert value is request.json_sync()
        return {"value": value}

    app.add_route("/echo/{key}" if template else "/echo/one", echo, methods=["POST"])

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    sent = []

    async def send(message):
        sent.append(message)

    monkeypatch.setattr(Request, "__init__", count_request)

    def unexpected(*args, **kwargs):
        pytest.fail("extra request")

    monkeypatch.setattr(hot_access, "Request", unexpected)
    monkeypatch.setattr(transport_extract, "Request", unexpected)
    monkeypatch.setattr(json, "loads", count_decode)
    await app(
        {
            "type": "http",
            "method": "POST",
            "path": "/echo/one",
            "query_string": b"tag=a&tag=b",
            "headers": [(b"content-type", b"application/json"), (b"x-test", b"value")],
        },
        receive,
        send,
    )
    assert len(created) == len(observed) == 1 and created[0] is observed[0]
    if body != b"{":
        assert len(decoded) == 1
    assert sent[0]["status"] == 200
    assert loads(sent[-1]["body"]) == (
        {"invalid": True} if body == b"{" else {"value": loads(body)}
    )


@pytest.mark.asyncio
async def test_plain_route_fusion_omits_empty_schema_work(monkeypatch):
    from tigrbl_kernel import operation_chain
    from tigrbl_atoms.atoms.egress import asgi_send
    from tigrbl_atoms.atoms.wire import plain_output

    phases = []
    compile_run = operation_chain.compile_run

    def record(entries, *args, **kwargs):
        phases.extend(phase for phase, _, _ in entries)
        return compile_run(entries, *args, **kwargs)

    def unexpected(*args, **kwargs):
        pytest.fail("plain route used generic output processing")

    monkeypatch.setattr(operation_chain, "compile_run", record)
    monkeypatch.setattr(asgi_send, "_find_http_stream_binding", unexpected)

    app = TigrblApp()

    @app.get("/plain")
    async def plain():
        return {"ok": True}

    sent = []
    await _call(app, "/plain", sent)
    assert ("GET", "/plain") in app.runtime._asgi_entry_point._http_cache[2].exact
    assert not phases  # No generic lifecycle runs needed for the linked response.
    # A warm invocation must not fall back to the generic schema pipeline.
    monkeypatch.setattr(plain_output, "ROUTE_STEPS", (unexpected,))
    warm = []
    await _call(app, "/plain", warm)
    _assert_response(warm, 200, sent[-1]["body"])
    assert json.loads(sent[-1]["body"]) == {"ok": True}

@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("template", [False, True])
async def test_linked_unary_routes_skip_packed_dispatch(monkeypatch, method, template):
    from tigrbl_runtime.executors.ctx.hot_namespaces import _HotNamespaceDict, _HotTemp

    app = TigrblApp()
    calls = []

    async def update(request: Request, item="default"):
        calls.append((item, request.path_params, await request.json()))
        return {"item": item}

    app.add_route(
        "/objects/{item}" if template else "/objects/one",
        update,
        methods=[method],
        status_code=201,
    )
    app.runtime.compile(app)

    def unexpected(*args, **kwargs):
        pytest.fail(
            "linked HTTP operation entered packed dispatch or compatibility state"
        )

    monkeypatch.setattr(app.runtime.executors["packed"], "invoke", unexpected)
    monkeypatch.setattr(_HotTemp, "get", unexpected)
    monkeypatch.setattr(_HotNamespaceDict, "get", unexpected)
    sent = []
    chunks = iter([b'{"v":', b"2}"])

    async def receive():
        chunk = next(chunks)
        return {
            "type": "http.request",
            "body": chunk,
            "more_body": chunk.endswith(b":"),
        }

    async def send(message):
        sent.append(message)

    await app(
        {
            "type": "http",
            "method": method,
            "path": "/objects/one",
            "headers": [(b"content-type", b"application/json")],
            "query_string": b"",
        },
        receive,
        send,
    )
    item = "one" if template else "default"
    assert calls == [(item, {"item": item} if template else {}, {"v": 2})]
    _assert_response(
        sent, 201, json.dumps({"item": item}, separators=(",", ":")).encode()
    )


@pytest.mark.asyncio
async def test_linked_route_resumes_dynamic_projection_once():
    app = TigrblApp()
    calls = []

    @app.get("/values/{item}")
    async def values(item):
        calls.append(item)
        if item == "raw":
            return Response(status_code=202, body=b"raw")
        if item == "error":
            raise ValueError("failed")
        return {"item": item}

    for item, status in [("raw", 202), ("error", 400), ("next", 200)]:
        sent = []
        await _call(app, f"/values/{item}", sent)
        _assert_response(sent, status, sent[-1]["body"])
    assert calls == ["raw", "error", "next"]


@pytest.mark.asyncio
async def test_ineligible_exact_route_blocks_linked_template():
    app = TigrblApp()

    @app.get("/things/secure")
    async def guarded(ctx):
        key = "op"
        return {"op": ctx.get(key)}

    @app.get("/things/{name}")
    async def wildcard(name):
        return {"wildcard": name}

    sent = []
    await _call(app, "/things/secure", sent)
    assert json.loads(sent[-1]["body"]) == {"op": "guarded"}


@pytest.mark.asyncio
async def test_linked_route_rechecks_database_owner(monkeypatch):
    app = TigrblApp()

    @app.get("/plain")
    async def plain():
        return {"ok": True}

    await _call(app, "/plain", [])
    acquired = []

    def acquire(**kwargs):
        acquired.append(kwargs["op_alias"])
        return None

    monkeypatch.setattr(app, "_tigrbl_runtime_acquire_db", acquire)
    await _call(app, "/plain", [])
    assert acquired == ["plain"]


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", [True, False])
async def test_route_policy_is_a_fusion_barrier(blocked):
    from tigrbl_typing.status.exceptions import HTTPException

    app = TigrblApp()
    events = []

    async def authorize():
        events.append("security")
        if blocked:
            raise HTTPException(status_code=403, detail="Denied")

    def prepare():
        events.append("dependency")

    async def endpoint():
        events.append("handler")
        return {"ok": True}

    app.add_route(
        "/policy",
        endpoint,
        methods=["GET"],
        security_dependencies=[Depends(authorize)],
        dependencies=[Depends(prepare)],
    )
    sent = []
    await _call(app, "/policy", sent)
    assert events == (
        ["security"] if blocked else ["security", "dependency", "handler"]
    )
    assert sent[0]["status"] == (403 if blocked else 200)


@pytest.mark.asyncio
async def test_context_request_materializes_only_when_read(monkeypatch):
    from tigrbl_runtime.executors.packed import hot_access

    app = TigrblApp()
    requests = []
    factory = hot_access.Request

    def counted(*args, **kwargs):
        request = factory(*args, **kwargs)
        requests.append(request)
        return request

    @app.get("/inspect")
    async def inspect_ctx(ctx):
        assert not requests
        assert ctx.op == "inspect_ctx"
        assert ctx.request is ctx.get("request")
        assert ctx.request.path == "/inspect"
        return {"ok": True}

    monkeypatch.setattr(hot_access, "Request", counted)
    sent = []
    await _call(app, "/inspect", sent)
    assert len(requests) == 1
    _assert_response(sent, 200, b'{"ok":true}')


@pytest.mark.asyncio
async def test_context_projection_binds_only_observed_inputs(monkeypatch):
    from tigrbl_runtime.executors.ctx.hot_namespaces import _HotNamespaceDict, _HotTemp

    app = TigrblApp()

    @app.get("/literal")
    async def literal(ctx):
        return {"name": ctx.get("op")}

    @app.get("/unused")
    async def unused(ctx):
        return {"ok": True}

    @app.get("/meta")
    def metadata(*, _ctx):
        return {"name": _ctx.op, "status": _ctx.status_code, "params": _ctx.path_params}

    def dep():
        return 3

    @app.get("/read/{key}")
    async def read(ctx, key="", value=Depends(dep)):
        await asyncio.sleep(0)
        return {
            "route": ctx.op,
            "path": ctx.path,
            "params": ctx.path_params,
            "method": ctx.method,
            "phase": ctx.phase,
            "target": ctx.target,
            "app": ctx.app is app and ctx.router is app,
            "key": key,
            "value": value,
        }

    app.runtime.compile(app)

    def forbidden(*args, **kwargs):
        pytest.fail("direct context read entered compatibility execution")

    monkeypatch.setattr(app.runtime.executors["packed"], "invoke", forbidden)
    monkeypatch.setattr(_HotTemp, "get", forbidden)
    monkeypatch.setattr(_HotNamespaceDict, "get", forbidden)

    async def fetch(path):
        sent = []
        await _call(app, path, sent)
        return json.loads(sent[-1]["body"])

    assert await fetch("/literal") == {"name": "literal"}
    assert await fetch("/unused") == {"ok": True}
    assert await fetch("/meta") == {"name": "metadata", "status": 200, "params": None}
    keys = ("a", "b")
    rows = await asyncio.gather(*(fetch(f"/read/{key}") for key in keys))
    for key, row in zip(keys, rows):
        assert row == {
            "route": "read",
            "path": f"/read/{key}",
            "params": {"key": key},
            "method": "GET",
            "phase": "HANDLER",
            "target": "custom",
            "app": True,
            "key": key,
            "value": 3,
        }


@pytest.mark.asyncio
async def test_context_projection_resumes_without_replaying_handler():
    app = TigrblApp()
    calls = []

    @app.get("/once/{item}")
    async def once(ctx):
        calls.append(ctx.op)
        if ctx.path.endswith("fail"):
            raise ValueError("failure")
        return Response(status_code=202, body=b"accepted")

    for item, status in (("raw", 202), ("fail", 400)):
        sent = []
        await _call(app, f"/once/{item}", sent)
        _assert_response(sent, status, sent[-1]["body"])
    assert calls == ["once", "once"]


def test_context_projection_rejects_opaque_uses():
    from tigrbl_kernel.route_handlers import _context_reads

    def write(ctx):
        ctx.op = "replaced"

    def escape(ctx, other):
        return ctx, other

    for fn in (
        write,
        escape,
        lambda ctx: ctx,
        lambda ctx: vars(ctx),
        lambda ctx: getattr(ctx, "op"),
        lambda ctx: ctx["op"],
        lambda ctx: ctx.get,
        lambda ctx, key: ctx.get(key),
        lambda ctx: lambda: ctx.op,
        lambda ctx: locals(),
    ):
        assert _context_reads(fn, {"ctx"}) is None


@pytest.mark.asyncio
async def test_projected_request_is_lazy_and_shared(monkeypatch):
    from tigrbl_atoms import _request

    app = TigrblApp()
    built = []
    original = _request.Request

    def construct(*args, **kwargs):
        built.append(1)
        return original(*args, **kwargs)

    @app.get("/lazy")
    async def lazy(ctx):
        before = len(built)
        return {
            "path": ctx.request.path,
            "before": before,
            "same": ctx.request is ctx.request,
        }

    @app.get("/shared/{key}")
    async def shared(ctx, request):
        return {"same": ctx.request is request, **ctx.request.path_params}

    def unexpected(*args, **kwargs):
        pytest.fail("request projection entered packed dispatch")

    monkeypatch.setattr(_request, "Request", construct)
    monkeypatch.setattr(app.runtime.executors["packed"], "invoke", unexpected)
    for path, expected in (
        ("/lazy", {"path": "/lazy", "before": 0, "same": True}),
        ("/shared/a", {"key": "a", "same": True}),
    ):
        sent = []
        await _call(app, path, sent)
        assert json.loads(sent[-1]["body"]) == expected
    assert built == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", [None, "http.response.start", "http.response.body"])
async def test_linked_completion_tracks_only_successful_sends(fail_at):
    from tigrbl_atoms.atoms.transport.completion_fence import defer_http_completion

    app = TigrblApp()
    completions = []
    calls = []

    @app.get("/send")
    async def handle(ctx):
        calls.append(ctx.op)
        return {"ok": True}

    scope = dict(type="http", method="GET", path="/send", headers=[], query_string=b"")

    async def complete(result):
        completions.append((result.emitted, result.failed, result.status))

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        if message["type"] == "http.response.start":
            assert sum(k == b"x-correlation-id" for k, _ in message["headers"]) == 1
        if message["type"] == fail_at:
            raise OSError("send failed")

    defer_http_completion(scope, complete)
    try:
        await app(scope, receive, send)
    except OSError:
        assert fail_at
    assert calls == ["handle"]
    status = None if fail_at == "http.response.start" else 200
    assert completions == [(fail_at is None, bool(fail_at), status)]


def test_linked_request_decodes_snapshots_once_on_demand(monkeypatch):
    from tigrbl_concrete._concrete import _request

    decoded = []
    headers, query = _request._decode_headers, _request._decode_query

    def read_headers(value):
        decoded.append("headers")
        return headers(value)

    def read_query(value):
        decoded.append("query")
        return query(value)

    monkeypatch.setattr(_request, "_decode_headers", read_headers)
    monkeypatch.setattr(_request, "_decode_query", read_query)
    scope = {"headers": [(b"X-Data", b"abc")], "query_string": b"x=1&x=2"}
    request = Request.from_linked_scope(scope, app=None)
    scope["headers"].clear()
    scope["query_string"] = b""
    assert not decoded
    assert request.headers["x-data"] == "abc"
    assert request.headers is request.headers
    assert decoded == ["headers"]
    assert request.query["x"] == ["1", "2"]
    assert request.query is request.query
    assert decoded == ["headers", "query"]
