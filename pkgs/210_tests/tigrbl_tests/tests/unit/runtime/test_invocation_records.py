"""Public mounted operations obey the same provider on all three carriers."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from tigrbl import TigrblApp
from tigrbl_core._spec import framing
from tigrbl_core._spec.serialization import JsonCodecSpec
from tigrbl_framing import RecordPlan


@pytest.fixture
def mounted(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    import invocation_frames as bench

    frame = bench.command()
    whole = framing.RecordSpec(
        JsonCodecSpec(),
        framing.WholeMessageFramingSpec(),
        application_frame=frame,
        max_record_bytes=512,
    )
    stream = replace(whole, record_framing=framing.LengthPrefixedFramingSpec())
    seen = []

    async def echo(ctx):
        seen.append((ctx.frame_value, dict(ctx.identity)))
        return ctx.payload

    async def other(ctx):
        return {"other": ctx.payload}

    op = bench.operation(echo, whole, stream)
    second = bench.operation(other, whole, stream, "other")
    return bench, op, second, seen


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["http", "ws", "wt"])
async def test_identity_ready_at_dispatch(mounted, carrier, monkeypatch):
    from tigrbl_kernel import invocation_records

    bench, op, _, seen = mounted
    dispatch = invocation_records.dispatch
    prepared = []

    async def capture(ctx, *args, **kwargs):
        identity = ctx["temp"]["identity"]
        prepared.append((identity["invocation_id"], identity["attempt_id"]))
        await dispatch(ctx, *args, **kwargs)

    monkeypatch.setattr(invocation_records, "dispatch", capture)
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    wire = plan.encode(dict(action="echo", input={}, tag=0))
    await bench.exchange(TigrblApp(ops=(op,)), carrier, [wire])
    assert len(prepared) == 1
    assert prepared == [(i["invocation_id"], i["attempt_id"]) for _, i in seen]


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["http", "ws", "wt"])
async def test_public_commands(mounted, carrier):
    bench, op, second, seen = mounted
    app = TigrblApp(ops=(op, second))
    record = op.bindings[2 if carrier == "wt" else 0].record
    plan = RecordPlan.link(record)
    commands = [
        dict(action="echo", input={"n": 1}, tag=0),
        dict(action="echo", input={"n": 2}),
        dict(action="other", input={"n": 3}, tag="last"),
        dict(action="Hidden.read", tag=4),
        dict(action="echo", tag=5),
        dict(action=[], tag=6),
    ]
    wire = plan.encode({"commands": commands})
    wires = [wire] if carrier == "ws" else [wire[:2], wire[2:]]
    sent = await asyncio.wait_for(
        bench.exchange(app, carrier, wires, gate_replies=False), 5
    )
    assert bench.bodies(sent) == [
        plan.encode(
            [
                {"answer": {"n": 1}, "tag": 0},
                {"answer": {"other": {"n": 3}}, "tag": "last"},
                {"failed": "unresolved"},
                {"failed": "parameters"},
                {"failed": "invalid"},
            ]
        )
    ]
    assert [v for v, _ in seen] == commands[:2]
    assert seen[0][1]["frame_id"] == 0
    assert "frame_id" not in seen[1][1]
    assert seen[0][1]["attempt_id"] != seen[1][1]["attempt_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["http", "ws", "wt"])
async def test_notification(mounted, carrier):
    bench, op, _, seen = mounted
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    wire = plan.encode(dict(action="echo", input={}))
    sent = await bench.exchange(
        TigrblApp(ops=(op,)), carrier, [wire], gate_replies=False
    )
    assert not bench.bodies(sent)
    assert len(seen) == 1
    if carrier == "http":
        assert sent[0]["status"] == 204


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["ws", "wt"])
async def test_persistent_invocation_identity(mounted, carrier):
    bench, op, _, seen = mounted
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    wire = plan.encode(dict(action="echo", input={}, tag=0))
    sent = await bench.exchange(
        TigrblApp(ops=(op,)),
        carrier,
        [wire + wire] if carrier == "wt" else [wire, wire],
        gate_replies=False,
    )
    assert bench.bodies(sent) == [plan.encode(dict(answer={}, tag=0))] * 2
    assert len({identity["invocation_id"] for _, identity in seen}) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wire,status", [(b"?", 400), (b"x" * 513, 413)], ids=["malformed", "oversize"]
)
async def test_http_rejected_record(mounted, wire, status):
    bench, op, _, seen = mounted
    sent = await bench.exchange(TigrblApp(ops=(op,)), "http", [wire])
    assert sent[0]["status"] == status
    assert not seen
    assert bench.bodies(sent) == [b'{"failed":"decode"}']


@pytest.mark.parametrize("index", [0, 1, 2])
def test_reject_duplicate_selector(mounted, index):
    _, op, second, _ = mounted
    with pytest.raises(ValueError, match="duplicate invocation selector"):
        app = TigrblApp(ops=(op, replace(second, bindings=(op.bindings[index],))))
        app.runtime.kernel.kernel_plan(app)


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["ws", "wt"])
async def test_bad_body_does_not_desync_next_record(mounted, carrier):
    bench, op, _, seen = mounted
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    bad = plan.new_framer().frame(b"?")
    good = plan.encode(dict(action="echo", input={}, tag=1))
    sent = await bench.exchange(
        TigrblApp(ops=(op,)), carrier, [bad, good], gate_replies=False
    )
    assert bench.bodies(sent) == [
        plan.encode({"failed": "decode"}),
        plan.encode(dict(answer={}, tag=1)),
    ]
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_benchmark_wire_parity(mounted):
    bench, *_ = mounted
    pytest.importorskip("msgpack")
    pytest.importorskip("cbor2")
    pytest.importorskip("tigrbl_codec_cbor")
    pytest.importorskip("tigrbl_codec_msgpack")
    for case in bench.cases(2):
        await asyncio.wait_for(bench.measure(case), 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["http", "ws", "wt"])
async def test_hooks_per_item(mounted, carrier):
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase

    bench, op, _, seen = mounted
    calls = []

    async def before(ctx):
        calls.append(("before", ctx.frame_value["input"]["n"]))

    async def after(ctx):
        calls.append(("after", ctx.frame_value["input"]["n"]))

    op = replace(
        op,
        hooks=(
            HookSpec(phase=HookPhase.PRE_HANDLER, fn=before),
            HookSpec(phase=HookPhase.POST_HANDLER, fn=after),
        ),
    )
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    wire = plan.encode(
        {"commands": [dict(action="echo", input={"n": i}, tag=i) for i in (1, 2)]}
    )
    sent = await bench.exchange(
        TigrblApp(ops=(op,)), carrier, [wire], gate_replies=False
    )
    assert bench.bodies(sent) == [
        plan.encode([dict(answer={"n": i}, tag=i) for i in (1, 2)])
    ]
    assert calls == [("before", 1), ("after", 1), ("before", 2), ("after", 2)]
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_cbor_rejected_record(mounted):
    pytest.importorskip("cbor2")
    pytest.importorskip("tigrbl_codec_cbor")
    from tigrbl_core._spec.serialization import CborCodecSpec

    bench, op, _, seen = mounted
    record = replace(op.bindings[0].record, codec=CborCodecSpec())
    op = replace(op, bindings=(replace(op.bindings[0], record=record),))
    sent = await bench.exchange(TigrblApp(ops=(op,)), "http", [bytes([0x1A])])
    assert sent[0]["status"] == 400
    assert not seen
    assert bench.bodies(sent) == [RecordPlan.link(record).encode({"failed": "decode"})]


@pytest.mark.parametrize("index", [0, 1, 2])
def test_invocation_needs_frame(mounted, index):
    _, op, _, _ = mounted
    binding = op.bindings[index]
    record = replace(binding.record, application_frame=None)
    changes = {"record": record}
    if index == 2:
        changes["stream_factory"] = None
    with pytest.raises(ValueError, match="requires an invocation frame"):
        app = TigrblApp(ops=(replace(op, bindings=(replace(binding, **changes),)),))
        app.runtime.kernel.kernel_plan(app)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_single_mount_links_operation_without_http_parameter_shape(mounted, index):
    from tigrbl_kernel.packed_access import HOT_RUNNER_COMPILED_PARAM

    _, op, _, _ = mounted
    binding = op.bindings[index]
    app = TigrblApp(ops=(replace(op, bindings=(binding,)),))
    plan = app.runtime.kernel.kernel_plan(app)
    mount = "POST /cmd" if index == 0 else binding.path
    program = plan.proto_indices[binding.proto]["methods"][mount]["echo"]["meta_index"]
    hot = plan.packed.hot_op_plans[program]
    assert hot.program_hot_runner_id == HOT_RUNNER_COMPILED_PARAM
    assert hot.decoded_invocation


@pytest.mark.asyncio
async def test_http_mount_precedes_legacy_scope_probe(mounted, monkeypatch):
    from tigrbl_kernel import packed_dispatch

    bench, op, _, seen = mounted
    app = TigrblApp(ops=(op,))
    plan = RecordPlan.link(op.bindings[0].record)
    wire = plan.encode(dict(action="echo", input={"n": 3}, tag=1))

    def unexpected(*args, **kwargs):
        pytest.fail("a matched invocation should not probe the legacy endpoint")

    monkeypatch.setattr(packed_dispatch, "prepare_exact_scope", unexpected)
    sent = await bench.exchange(app, "http", [wire[:1], wire[1:]])
    assert sent[0]["status"] == 200
    assert bench.bodies(sent) == [plan.encode(dict(answer={"n": 3}, tag=1))]
    assert len(seen) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["http", "ws", "wt"])
async def test_completed_handler_avoids_stage_snapshot(mounted, monkeypatch, carrier):
    from tigrbl_runtime.executors.ctx.context import _Ctx
    from tigrbl_atoms.types import OperatedCtx

    bench, op, _, seen = mounted
    original = _Ctx.promote

    def promote(self, cls, **updates):
        assert cls is not OperatedCtx
        return original(self, cls, **updates)

    monkeypatch.setattr(_Ctx, "promote", promote)
    plan = RecordPlan.link(op.bindings[2 if carrier == "wt" else 0].record)
    wire = plan.encode(dict(action="echo", input={}, tag=0))
    sent = await bench.exchange(
        TigrblApp(ops=(op,)), carrier, [wire], gate_replies=False
    )
    assert bench.bodies(sent) == [plan.encode(dict(answer={}, tag=0))]
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_handler_stage_contract_and_compiled_fallback():
    from types import SimpleNamespace
    from tigrbl_atoms.atoms.sys.handler_custom import INSTANCE
    from tigrbl_atoms.types import OperatedCtx

    calls = []

    async def handler(obj, ctx):
        calls.append(obj)
        return 0

    ctx = SimpleNamespace(handler=handler, promote=lambda cls: cls)
    await INSTANCE.__tigrbl_hot_run__(None, ctx)
    assert ctx.result == 0
    await INSTANCE.__tigrbl_hot_run__(None, ctx)
    assert await INSTANCE(None, ctx) is OperatedCtx
    assert calls == [None]


def test_output_atoms_honor_schema_replacement():
    from types import SimpleNamespace
    from tigrbl_atoms.atoms.schema import collect_out
    from tigrbl_atoms.atoms.emit import readtime_alias
    from tigrbl_atoms.atoms.out import masking

    ctx = SimpleNamespace(
        temp={}, schema_out={"by_field": {}}, response_payload={"secret": "abcdefgh"}
    )
    collect_out._run(None, ctx)
    assert ctx.temp["schema_out"] is not ctx.schema_out
    readtime_alias._run(None, ctx)
    ctx.temp["schema_out"] = {"by_field": {"secret": {"sensitive": True}}}
    masking._run(None, ctx)
    assert ctx.response_payload["secret"] != "abcdefgh"
    assert ctx.response_payload["secret"].endswith("efgh")


def test_final_result_preserves_hook_changes_and_response_identity():
    from tigrbl_runtime.executors.phase_runner import _final_result
    from tigrbl_runtime.executors.ctx.context import _Ctx

    mapping = _Ctx._plain_result_type
    value = mapping(x=False, y=None, z=b"bytes")
    result = _final_result(value)
    assert type(result) is dict and result == value
    value[1] = (mapping({2: "late"}),)
    assert 1 not in result
    assert _final_result(value)["1"] == [{"2": "late"}]
    response = mapping(status_code=204, body=b"")
    assert _final_result(response) is response


@pytest.mark.asyncio
@pytest.mark.parametrize("reuse", [True, False])
async def test_http_reader_and_writer_lifetime(mounted, monkeypatch, reuse):
    import tigrbl_framing_whole_message as whole

    bench, op, _, seen = mounted
    plan = RecordPlan.link(op.bindings[0].record)
    wire = plan.encode(dict(action="echo", input={}, tag=0))
    answer = plan.encode(dict(answer={}, tag=0))
    if not reuse:
        caps = replace(whole.CAPABILITIES, stateless_messages=False)
        monkeypatch.setattr(whole, "CAPABILITIES", caps)
        monkeypatch.setattr(whole.WholeMessageFramer, "capabilities", caps)
    app = TigrblApp(ops=(replace(op, bindings=(op.bindings[0],)),))
    new_framer = RecordPlan.new_framer
    created = []

    def track(self):
        framer = new_framer(self)
        created.append(framer)
        return framer

    monkeypatch.setattr(RecordPlan, "new_framer", track)
    app.runtime.kernel.kernel_plan(app)
    initial = len(created)
    for chunks, code in (
        ([wire], 200),
        ([b"?"], 400),
        ([b"x" * 512, b"!"], 413),
        ([wire[:2], wire[2:]], 200),
    ):
        sent = await bench.exchange(app, "http", chunks)
        assert sent[0]["status"] == code
        if code == 200:
            assert bench.bodies(sent) == [answer]
    assert len(seen) == 2
    # Stateful mounts instantiate three readers and four writers.
    assert len(created) - initial == (0 if reuse else 7)


@pytest.mark.parametrize("framing_kind", ["bytes", "jsonrpc"])
def test_wt_projection_is_scoped_and_checks_each_event(monkeypatch, framing_kind):
    from unittest.mock import Mock
    from tigrbl_atoms.atoms.transport.asgi import _asgi_webtransport as wt
    from tigrbl_atoms.runtime_channel import WebTransportSessionState

    validate = Mock(wraps=wt.validate_webtransport_event_payload)
    monkeypatch.setattr(wt, "validate_webtransport_event_payload", validate)
    session = WebTransportSessionState("s")
    payload = dict(
        session_id="s",
        stream_id=4,
        stream_direction="bidi",
        stream_initiator="client",
        framing=framing_kind,
        more=True,
        data=b"x",
    )

    def receive(**changes):
        return wt.project_payload(
            session, "webtransport.stream.receive", "receive", dict(payload, **changes)
        )

    receive()["lane"] = "changed"
    assert receive(data=b"second")["lane"] == "bidi_stream"
    assert validate.call_count == 1
    with pytest.raises(ValueError, match="session"):
        receive(session_id="foreign")
    with pytest.raises(ValueError):
        receive(stream_initiator="server")
    with pytest.raises(ValueError):
        receive(datagram_id=2)
    with pytest.raises(ValueError):
        receive(framing="unknown-framing")
    assert validate.call_count == 4
    receive(stream_id=8)
    assert validate.call_count == 5
    receive(more=False)
    with pytest.raises(ValueError, match="closed"):
        receive()
    wt.project_payload(
        session, "webtransport.stream.send", "send", dict(payload, more=False)
    )
    lane = session.streams["4"]
    assert (lane.chunks_received, lane.chunks_sent) == (3, 1)
    assert lane.closed


def test_session_writer_is_bound_to_one_plan_and_session():
    from tigrbl_atoms.atoms.session.control_records import session_writer

    first, second = object(), object()
    state = {}
    writer = session_writer(state, first, object)
    assert session_writer(state, first, object) is writer
    assert session_writer({}, first, object) is not writer
    assert session_writer(state, second, object) is not writer


@pytest.mark.asyncio
async def test_wt_fragmented_commands_keep_one_projection_and_resolver(
    mounted, monkeypatch
):
    from unittest.mock import Mock
    from tigrbl_atoms.atoms.transport.asgi import _asgi_webtransport as wt
    from tigrbl_kernel import invocation_records

    bench, op, _, seen = mounted
    plan = RecordPlan.link(op.bindings[2].record)
    wire = plan.encode(dict(action="echo", input={}, tag=1))
    validate = Mock(wraps=wt.validate_webtransport_event_payload)
    resolver = Mock(wraps=invocation_records._resolver)
    monkeypatch.setattr(wt, "validate_webtransport_event_payload", validate)
    monkeypatch.setattr(invocation_records, "_resolver", resolver)
    sent = await bench.exchange(
        TigrblApp(ops=(op,)),
        "wt",
        [wire[:1], wire[1:3], wire[3:], wire],
        gate_replies=False,
    )
    assert bench.bodies(sent) == [plan.encode(dict(answer={}, tag=1))] * 2
    assert len(seen) == 2
    assert resolver.call_count == 1
    assert validate.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "http.response.start", "http.response.body"])
@pytest.mark.parametrize("server_binding", [True, False])
async def test_buffered_completion_and_correlation(mounted, failure, server_binding):
    from tigrbl_atoms.atoms.transport.completion_fence import defer_http_completion

    bench, op, _, seen = mounted
    app = TigrblApp(ops=(op,))
    bound = []
    completions = []

    async def completed(result):
        completions.append(result)

    async def exchange(scope, receive, send):
        defer_http_completion(scope, completed)

        async def output(message):
            if message["type"] == failure:
                raise OSError("send failed")
            if message["type"] == "http.response.start":
                if bound:
                    assert all(k != b"x-correlation-id" for k, _ in message["headers"])
                    message["headers"].append((b"x-correlation-id", bound[0]))
            await send(message)

        def bind(value):
            if server_binding:
                bound.append(value)
            return server_binding

        output.bind_tigr_correlation = bind
        await app(scope, receive, output)

    plan = RecordPlan.link(op.bindings[0].record)
    wire = plan.encode(dict(action="echo", input={}, tag=0))
    if failure:
        with pytest.raises(OSError, match="send failed"):
            await bench.exchange(exchange, "http", [wire])
    else:
        sent = await bench.exchange(exchange, "http", [wire])
        correlations = [v for k, v in sent[0]["headers"] if k == b"x-correlation-id"]
        assert correlations == [seen[0][1]["correlation_id"].encode("ascii")]
    assert bool(bound) == server_binding
    assert len(completions) == 1
    result = completions[0]
    assert result.status == (None if failure == "http.response.start" else 200)
    assert result.failed == bool(failure)
    assert result.body_sent == result.emitted == (failure is None)


@pytest.mark.asyncio
async def test_http_mount_keeps_head_body_and_headers_isolated(mounted):
    from unittest.mock import AsyncMock

    _, op, _, seen = mounted
    binding = replace(op.bindings[0], methods=("POST", "HEAD"))
    app = TigrblApp(ops=(replace(op, bindings=(binding,)),))
    plan = RecordPlan.link(binding.record)
    wire = plan.encode(dict(action="echo", input={}, tag=1))
    answer = plan.encode(dict(answer={}, tag=1))
    for method in ("POST", "HEAD", "POST"):
        scope = dict(
            type="http",
            scheme="http",
            method=method,
            path="/cmd",
            http_version="1.1",
            state={},
            headers=[],
            query_string=b"",
        )
        send = AsyncMock()
        await app(
            scope, AsyncMock(return_value=dict(type="http.request", body=wire)), send
        )
        start, body = [call.args[0] for call in send.await_args_list]
        headers = dict(start["headers"])
        assert start["status"] == 200
        if method == "HEAD":
            assert body["body"] == b""
            assert b"content-length" not in headers and b"content-type" not in headers
        else:
            assert body["body"] == answer
            assert int(headers[b"content-length"]) == len(answer)
            assert headers[b"content-type"] == b"application/octet-stream"
        start["headers"].clear()
    assert len(seen) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("trace", [False, True])
async def test_wt_bound_continuations_keep_channel_views_local(
    mounted, monkeypatch, trace
):
    from unittest.mock import AsyncMock, Mock
    from tigrbl_atoms.atoms.transport.asgi import _asgi_context
    from tigrbl_kernel import invocation_records

    bench, op, _, seen = mounted
    app = TigrblApp(ops=(op,))
    plan = RecordPlan.link(op.bindings[2].record)
    wire = plan.encode(dict(action="echo", input={}, tag=1))
    original = invocation_records.dispatch
    captures = []
    receive = Mock(wraps=_asgi_context.receive_webtransport)
    monkeypatch.setattr(_asgi_context, "receive_webtransport", receive)

    async def observe(ctx, *args, **kwargs):
        channel = ctx["channel"]
        state = channel.state
        identity = ctx["temp"]["identity"]
        message = ctx["channel_message"]
        sid = message["stream_id"]
        assert state["stream_id"] == identity["stream_id"] == sid
        assert state["last_event"] is message
        assert list(state["receive_queue"]) == [message]
        assert ctx["body"] == wire
        assert "changed" not in channel.headers
        assert state["event_projection"]["lane"] == "bidi_stream"
        assert ctx["channel_event_projection"]["lane"] == "bidi_stream"
        channel.headers["changed"] = "yes"
        state["event_projection"]["lane"] = "changed"
        captures.append((sid, identity["stream_correlation_id"], channel))
        return await original(ctx, *args, **kwargs)

    monkeypatch.setattr(invocation_records, "dispatch", observe)
    events = [dict(type="webtransport.connect", session_id="s")]
    events.extend(bench.event(wire, sid) for sid in (4, 8, 4, 8, 4, 8))
    events.extend(bench.event(b"", sid, more=False) for sid in (4, 8))
    events.append(dict(type="webtransport.disconnect", session_id="s"))
    scope = bench.scope()
    if trace:
        from tigrbl_atoms.atoms.transport.asgi_channel import webtransport_scope_state

        webtransport_scope_state(scope)["trace_events"] = True
    await app(scope, AsyncMock(side_effect=events), AsyncMock())
    assert len(seen) == len(captures) == 6
    assert len({id(ch) for _, _, ch in captures}) == 6
    assert len({(sid, key) for sid, key, _ in captures}) == 2
    assert len({key for _, key, _ in captures}) == 2
    # Connect, both stream opens, disconnect. Observers also see all continuations.
    assert receive.call_count == (10 if trace else 4)
