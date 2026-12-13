"""Composition and provider contracts. Optional wheels qualify when installed."""

import pytest
from tigrbl_atoms.atoms.framing.records import RecordPlan
from tigrbl_codecs import link_codec
from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    BindingCapabilities,
    BytesCodecSpec,
    CborCodecSpec,
    DatagramFramingSpec,
    DelimiterFramingSpec,
    FixedLayoutCodecSpec,
    FixedLayoutFieldSpec,
    FixedSizeFramingSpec,
    HttpJsonRpcBindingSpec,
    JsonCodecSpec,
    JsonRpcProtocolSpec,
    JsonRpcFramingSpec,
    LengthPrefixedFramingSpec,
    MessagePackCodecSpec,
    NegotiationSpec,
    ProtobufCodecSpec,
    ProtocolSessionSpec,
    ProtocolStreamSpec,
    RecordSpec,
    StreamFactorySpec,
    SubprotocolSpec,
    TextCodecSpec,
    VarintLengthFramingSpec,
    WebSocketBindingSpec,
    WebTransportBindingSpec,
    WholeMessageFramingSpec,
    WsBindingSpec,
    normalize_binding_spec,
    resolve_binding_path,
)
from tigrbl_framing import Framer
from tigrbl_kernel.application_protocol import link_session

CAPS = BindingCapabilities(
    ("ws", "wss", "webtransport"),
    ("client:bidirectional", "server:unidirectional", "client:unidirectional"),
    1200,
    True,
)


def test_paths_and_imports():
    from tigrbl import JsonCodecSpec as public
    from tigrbl_core._spec.binding_spec import WsBindingSpec as historic

    assert public is JsonCodecSpec
    assert historic is WsBindingSpec
    for proto in ("ws", "wss"):
        for cls in (WsBindingSpec, WebSocketBindingSpec):
            assert cls(proto=proto).path == "/" + proto
            assert cls(proto=proto, path="/").path == "/"
    assert WebTransportBindingSpec().path == "/wt"
    for proto in ("http.jsonrpc", "https.jsonrpc"):
        for path in ("/rpc", "/custom", "/"):
            b = HttpJsonRpcBindingSpec(
                proto, "test", path=None if path == "/rpc" else path
            )
            assert normalize_binding_spec(b).path == path
            assert b.endpoint == "default"
    assert resolve_binding_path("ws", router_default="/r", app_default="/a") == "/r"
    with pytest.raises(ValueError):
        WsBindingSpec("ws", path="")


@pytest.mark.parametrize(
    "codec,value",
    [
        (JsonCodecSpec(), {"x": 1}),
        (TextCodecSpec(), "abc"),
        (BytesCodecSpec(), b"abc"),
        (MessagePackCodecSpec(), {"x": b"abc"}),
        (CborCodecSpec(), {"x": b"abc"}),
    ],
)
def test_value_roundtrip(codec, value):
    if codec.kind in ("cbor", "msgpack"):
        pytest.importorskip("tigrbl_codec_" + codec.kind)
    plan = RecordPlan.link(RecordSpec(codec, LengthPrefixedFramingSpec()))
    data = plan.encode(value)
    assert plan.reader().feed(data, final=True) == [value]
    with pytest.raises(ValueError, match="unsupported target"):
        RecordPlan.link(plan.spec, target="native")


def test_fixed_layout():
    pytest.importorskip("tigrbl_codec_fixed")
    spec = FixedLayoutCodecSpec(fields=(FixedLayoutFieldSpec("x", "uint32"),))
    codec = link_codec(spec)
    assert codec.encode({"x": 258}) == bytes.fromhex("00000102")
    assert codec.decode(codec.encode({"x": 2})) == {"x": 2}
    with pytest.raises(ValueError):
        RecordSpec(spec, FixedSizeFramingSpec(3))


def test_descriptor_bundle():
    pytest.importorskip("tigrbl_codec_protobuf")
    from google.protobuf.descriptor_pb2 import FileDescriptorSet

    desc = FileDescriptorSet()
    file = desc.file.add(name="demo.proto", package="demo")
    file.message_type.add(name="Item").field.add(
        name="count", number=1, type=5, label=1
    )
    codec = link_codec(
        ProtobufCodecSpec(descriptor_set=desc.SerializeToString(), message="demo.Item")
    )
    assert codec.encode({"count": 42}) == b"\x08*"
    assert codec.decode(b"\x08*").count == 42


@pytest.mark.parametrize(
    "spec",
    [
        LengthPrefixedFramingSpec(),
        LengthPrefixedFramingSpec(2, "little"),
        VarintLengthFramingSpec(),
        VarintLengthFramingSpec("quic"),
        FixedSizeFramingSpec(256),
        DelimiterFramingSpec(b"\r\n"),
    ],
)
def test_fragmentation(spec):
    body = b"a" * 256
    wire = Framer(spec).frame(body)
    for i in range(len(wire) + 1):
        parser = Framer(spec)
        assert parser.feed(wire[:i]) + parser.feed(wire[i:] + wire) == [body, body]
        assert parser.finish() == []
    parser.feed(wire[:-1])
    with pytest.raises(ValueError, match="incomplete"):
        parser.finish()
    assert not parser.remainder


def test_limits():
    with pytest.raises(ValueError):
        Framer(LengthPrefixedFramingSpec()).feed(bytes.fromhex("00300001"))
    with pytest.raises(ValueError):
        Framer(DatagramFramingSpec(1)).feed(b"12")
    with pytest.raises(ValueError):
        Framer(VarintLengthFramingSpec()).feed(b"\x80" * 10)


def test_session_serde_and_negotiation():
    protocol = ApplicationProtocolSpec(
        "chat", "1", record=RecordSpec(JsonCodecSpec(), WholeMessageFramingSpec())
    )
    mappings = (
        SubprotocolSpec("Chat.V1", protocol),
        SubprotocolSpec("jsonrpc", JsonRpcProtocolSpec()),
    )
    b = WsBindingSpec("wss", subprotocols=mappings)
    assert WsBindingSpec.from_json(b.to_json()) == b
    plans = link_session(normalize_binding_spec(b), CAPS)
    assert plans.select(["jsonrpc", "Chat.V1"]).protocol == protocol
    with pytest.raises(ValueError):
        plans.select(["chat.v1"])
    with pytest.raises(ValueError):
        plans.select([])
    with pytest.raises(ValueError):
        WsBindingSpec("ws", subprotocols=mappings * 2)
    assert (
        NegotiationSpec(preference="client").select(mappings, ["jsonrpc", "Chat.V1"])
        == mappings[1]
    )


def test_jsonrpc_presets():
    binding = WsBindingSpec("wss", protocol=JsonRpcProtocolSpec())
    assert binding.subprotocols == ("jsonrpc",)
    plan = link_session(binding, CAPS).select(["jsonrpc"])
    message = {"jsonrpc":"2.0", "id":1, "method":"echo"}
    raw = b'{"jsonrpc":"2.0","id":1,"method":"echo"}'
    assert plan.records["message"].encode(message) == raw
    control = (
        link_session(WebTransportBindingSpec(protocol=JsonRpcProtocolSpec()), CAPS)
        .select([])
        .records["control"]
    )
    with pytest.raises(ValueError):
        control.encode({"id":1})
    for record in (plan.records["message"], control):
        assert type(record.spec.codec) is JsonCodecSpec
        assert isinstance(record.spec.application_frame, JsonRpcFramingSpec)
    x = control.encode(message)
    assert x == len(raw).to_bytes(4,"big") + raw
    a, b = control.reader(), control.reader()
    assert a.feed(x[:5]) == []
    assert b.feed(x) == [message]
    assert a.feed(x[5:]) == [message]


def test_invalid_factory():
    stream = ProtocolStreamSpec(
        "work",
        "bidirectional",
        RecordSpec(JsonCodecSpec(), LengthPrefixedFramingSpec()),
    )
    factory = StreamFactorySpec(stream, "server", "per_invocation")
    with pytest.raises(ValueError):
        ProtocolSessionSpec((factory, factory))
    protocol = ApplicationProtocolSpec(
        "demo", "1", session=ProtocolSessionSpec((factory,))
    )
    with pytest.raises(ValueError, match="server:bidirectional"):
        link_session(WebTransportBindingSpec(protocol=protocol), CAPS)


@pytest.mark.parametrize("name", ["agentbus", "haptics", "moqt", "mqtt"])
def test_extension(name):
    ext = pytest.importorskip("tigrbl_subprotocol_" + name)
    mapping = ext.registration()
    binding = (
        WsBindingSpec("wss", subprotocols=(mapping,))
        if name == "mqtt"
        else WebTransportBindingSpec(subprotocols=(mapping,))
    )
    assert type(binding).from_json(binding.to_json()) == binding
    if name == "moqt":
        with pytest.raises(ValueError, match="no record mapping"):
            link_session(binding, CAPS)
        return
    plan = link_session(binding, CAPS).select([mapping.token])
    if name == "haptics":
        value = dict(
            sequence=1, timestamp_us=2, duration_ms=20, intensity=5, actuator=0
        )
        assert plan.records["pulse"].encode(value) == bytes.fromhex(
            "00000001000000000000000200140500"
        )
    if name == "mqtt":
        reader = ext.PacketReader()
        assert reader.feed(b"\xc0") == []
        assert reader.feed(b"\x00\xc0\x00") == [b"\xc0\x00"] * 2
    if name == "agentbus":
        obj = dict(kind="hello", session_id="s", stream_id="1", body={})
        assert ext.decode_legacy(ext.encode_legacy(obj)) == obj


@pytest.mark.asyncio
async def test_deny_before_accept():
    from types import SimpleNamespace

    from tigrbl_kernel.protocol_chains.websocket import (
        build_websocket_jsonrpc_session_handler,
    )

    sent = []

    async def send(event):
        sent.append(event)

    await build_websocket_jsonrpc_session_handler(object())(
        {
            "channel": SimpleNamespace(send=send, state={}),
            "scope": {"type": "websocket", "subprotocols": ["other"]},
            "temp": {},
        }
    )
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_portable_graph_has_no_python_import_path():
    from tigrbl_core._spec import PortableSpecs

    portable = PortableSpecs()
    binding = WebTransportBindingSpec(
        subprotocols=(SubprotocolSpec("rpc.v1", JsonRpcProtocolSpec()),)
    )
    raw = portable.dumps(binding)
    assert "tigrbl_core" not in raw
    assert portable.loads(raw) == binding
    assert portable.fingerprint(binding) == portable.fingerprint(portable.loads(raw))
    with pytest.raises(ValueError):
        portable.loads(
            raw.replace("tigrbl.bindings.WebTransportBindingSpec@1", "unknown@1")
        )


def test_factory_reservation_timeout_and_scope():
    from tigrbl_kernel.stream_factory import StreamFactories

    agentbus = pytest.importorskip("tigrbl_subprotocol_agentbus")
    binding = WebTransportBindingSpec(subprotocols=(agentbus.registration(),))
    plans = link_session(binding, CAPS)
    assert plans.select_token(("agentbus.v1",)) == "agentbus.v1"
    plan = plans.select(["agentbus.v1"])
    state = StreamFactories(plan)
    state.reserve("req1", "control", "primary", initiator="client", now=0)
    with pytest.raises(ValueError, match="limit"):
        state.reserve("req2", "control", "other", initiator="client", now=1)
    assert state.expire(11) == ("req1",)
    with pytest.raises(ValueError):
        state.attach("req1", "late", now=12)
    encoded = plan.records["work"].encode({"kind": "agent.invoke"})
    for k in ("a", "b"):
        state.reserve(k, "work", k, initiator="client", now=0)
        state.attach(k, k, now=1)
    assert state.feed("a", encoded[:5]) == []
    assert state.feed("b", encoded) == [{"kind": "agent.invoke"}]
    state.release("b")
    assert state.feed("a", encoded[5:]) == [{"kind": "agent.invoke"}]
    state.close()
    assert not state.active and not state.pending
    with pytest.raises(ValueError):
        state.reserve("x", "work", "x", initiator="client", now=15)


@pytest.mark.asyncio
async def test_linked_asgi_session_routes():
    from tigrbl_kernel.session_routes import SessionRoutes

    seen = []
    sent = []

    async def app(scope, receive, send):
        seen.append(scope["state"])
        await send({"type": scope["type"] + ".accept"})

    async def send(message):
        sent.append(message)

    routes = SessionRoutes(
        app,
        [
            WsBindingSpec("wss", protocol=JsonRpcProtocolSpec()),
            WebTransportBindingSpec(
                subprotocols=(SubprotocolSpec("rpc.v1", JsonRpcProtocolSpec()),)
            ),
        ],
        CAPS,
    )
    await routes(
        {
            "type": "websocket",
            "scheme": "wss",
            "path": "/wss",
            "subprotocols": ["jsonrpc"],
        },
        None,
        send,
    )
    assert sent[-1] == dict(type="websocket.accept", subprotocol="jsonrpc")
    await routes(
        {"type": "websocket", "scheme": "wss", "path": "/wss", "subprotocols": []},
        None,
        send,
    )
    assert sent[-1]["type"] == "websocket.close" and len(seen) == 1
    token = routes.webtransport_protocol_routes["/wt"](["rpc.v1"])
    await routes(
        {
            "type": "webtransport",
            "path": "/wt",
            "ext": {
                "webtransport": {
                    "offered_protocols": [token],
                    "selected_protocol": token,
                }
            },
        },
        None,
        send,
    )
    assert seen[-1]["tigrbl.selected_protocol"] == "rpc.v1"
    assert all(item["tigrbl.factories"].closed for item in seen)


def test_immutable_registry_and_carrier_token_grammar():
    from tigrbl_core._spec import CodecRegistrySpec, PortableSpecs

    spec = CodecRegistrySpec((("text", TextCodecSpec()),))
    assert (
        PortableSpecs().loads(PortableSpecs().dumps(spec)).resolve("text")
        == TextCodecSpec()
    )
    with pytest.raises(ValueError):
        CodecRegistrySpec(spec.entries + spec.entries)
    with pytest.raises(ValueError):
        WsBindingSpec(
            "ws",
            subprotocols=(SubprotocolSpec("invalid token", JsonRpcProtocolSpec()),),
        )
    with pytest.raises(ValueError):
        WebTransportBindingSpec(subprotocols=("unmapped",))


@pytest.mark.parametrize("name", ["agentbus", "haptics"])
@pytest.mark.asyncio
async def test_application_control_stream(name):
    from tigrbl_kernel.stream_factory import StreamFactories
    from tigrbl_ops_stream import StreamOperations

    ext = pytest.importorskip("tigrbl_subprotocol_" + name)
    mapping = ext.registration()
    binding = WebTransportBindingSpec(subprotocols=(mapping,))
    plan = link_session(binding, CAPS).select([mapping.token])
    state = StreamFactories(plan)
    ops = StreamOperations(state, clock=lambda: 10)
    ops.create_stream("a", "control", "first", initiator="client")
    ops.accept_stream("a", 0)
    wire = plan.records["control"].encode({"type": "ping", "id": "123"})
    assert await ext.receive_control(state, 0, wire[:2]) == []
    assert await ext.receive_control(state, 0, wire[2:], final=True) == [
        {"type": "pong", "correlation_id": "123"}
    ]
    assert state.states[0].receive_finished
    ops.finish_stream(0)
    assert not state.active
    from tigrbl import Table, bind, ops as declarations
    from tigrbl_core._spec.hook_spec import HookSpec
    from tigrbl_core._spec.hook_types import HookPhase
    from tigrbl_runtime.executors.kernel_executor import invoke_op

    seen = []

    class Controls(Table):
        ping = declarations.control(
            "ping",
            hooks=(
                HookSpec(
                    HookPhase.PRE_HANDLER, lambda ctx: seen.append(ctx["payload"]["id"])
                ),
            ),
        )

    bind(Controls)

    async def invoke(alias, payload):
        return await invoke_op(model=Controls, alias=alias, ctx={"payload": payload})

    ops.create_stream("hook", "control", "bound", initiator="client")
    ops.accept_stream("hook", 12)
    assert await ext.receive_control(state, 12, wire, invoke=invoke, final=True) == [
        {"type": "pong", "correlation_id": "123"}
    ]
    assert seen == ["123"]
    ops.finish_stream(12)
    ops.create_stream("b", "control", "second", initiator="client")
    ops.accept_stream("b", 4)
    with pytest.raises(ValueError, match="unknown control"):
        await ext.receive_control(
            state, 4, plan.records["control"].encode({"type": "close_session"})
        )
    assert not state.active
    if name == "agentbus":
        ops.create_stream("c", "work", "work", initiator="client")
        ops.accept_stream("c", 8)
        with pytest.raises(ValueError, match="control stream"):
            await ext.receive_control(state, 8, wire)
        assert 8 in state.active
        ops.close_stream(8)


@pytest.mark.asyncio
async def test_explicit_session_ops():
    from tigrbl import ops
    from tigrbl_kernel.stream_factory import StreamFactories

    ext = pytest.importorskip("tigrbl_subprotocol_agentbus")
    mapping = ext.registration()
    binding = WebTransportBindingSpec(subprotocols=(mapping,))
    plan = link_session(binding, CAPS).select([mapping.token])
    a, b = StreamFactories(plan), StreamFactories(plan)
    reserve = ops.stream("create_stream")
    ctx = {
        "scope": {"state": {"tigrbl.factories": a}},
        "payload": dict(
            request_id="r", role="control", instance="main", initiator="client"
        ),
    }
    await reserve.handler(ctx)
    assert "r" in a.pending and not b.pending
    await ops.stream("cancel_stream").handler({**ctx, "payload": {"request_id": "r"}})
    assert not a.pending
    assert (await ops.control("ping").handler({"payload": {}})) == {"type": "pong"}


@pytest.fixture
def agent_streams():
    from tigrbl_kernel.stream_factory import StreamFactories
    from tigrbl_ops_stream import StreamOperations

    mapping = pytest.importorskip("tigrbl_subprotocol_agentbus").registration()
    binding = WebTransportBindingSpec(subprotocols=(mapping,))
    plan = link_session(binding, CAPS).select([mapping.token])
    return StreamOperations(StreamFactories(plan), clock=lambda: 1)


def test_stream_half_close_and_credit(agent_streams):
    streams = agent_streams
    streams.create_stream("c", "control", "a", initiator="client")
    streams.accept_stream("c", 0)
    assert streams.bind_stream(0, "room") == "room"
    with pytest.raises(ValueError, match="conflicting"):
        streams.bind_stream(0, "other")
    for bad in (True, 0, -1, "1"):
        with pytest.raises(ValueError, match="positive"):
            streams.grant_credit(0, bad)
    streams.pause_stream(0)
    assert streams.grant_credit(0, 1) == 1
    with pytest.raises(BlockingIOError):
        streams.write_stream(0, {})
    streams.resume_stream(0)
    with pytest.raises(TypeError):
        streams.write_stream(0, object())
    wire = streams.write_stream(0, {"id": 0})
    assert streams.read_stream(0, wire[:1]) == []
    assert streams.read_stream(0, wire[1:], final=True) == [{"id": 0}]
    with pytest.raises(ValueError, match="finished"):
        streams.read_stream(0, b"")
    with pytest.raises(BlockingIOError):
        streams.write_stream(0, {})
    streams.grant_credit(0, 1)
    assert streams.write_stream(0, {"id": 0}) == wire
    assert streams.finish_stream(0)["stream_id"] == 0
    assert not streams.factories.active and not streams.factories.states


def test_uni_direction_and_termination(agent_streams):
    streams = agent_streams
    streams.create_stream("u", "upload", "a", initiator="client")
    streams.accept_stream("u", 2)
    with pytest.raises(ValueError, match="unavailable"):
        streams.write_stream(2, b"bad")
    assert streams.stop_sending(2)["action"] == "stop_sending"
    streams.create_stream("a", "artifact", "b", initiator="server")
    streams.accept_stream("a", 3)
    with pytest.raises(ValueError, match="unavailable"):
        streams.read_stream(3, b"bad")
    assert streams.write_stream(3, b"ok") == b"ok"
    streams.finish_stream(3)
    assert not streams.factories.active and not streams.factories.states


def test_rejection_reset_and_cancel(agent_streams):
    s = agent_streams
    s.create_stream("q", "control", "a", initiator="client")
    assert s.reject_stream("q", code="1")["code"] == 1
    assert not s.factories.pending
    for name in ("cancel_stream", "reset_stream", "close_stream"):
        s.create_stream(name, "control", "a", initiator="client")
        s.accept_stream(name, 0)
        assert getattr(s, name)(stream_id=0)["action"] == name
        assert not s.factories.states and not s.factories.active
