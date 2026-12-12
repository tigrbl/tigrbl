# Using composable records and session bindings

This guide covers the Python implementation of the [protocol proposal](../proposals/composable-codecs-framing-bindings-and-subprotocols.md). Use the updated workspace lock. The new package versions are local development versions.

## Choosing a binding

| Binding | Default local path |
|---|---|
| HTTP or HTTPS JSON-RPC | `/rpc` |
| WS | `/ws` |
| WSS | `/wss` |
| WebTransport | `/wt` |

Pass an explicit `path` to override the default, including `"/"`. WS and WSS paths follow the declared protocol. The HTTP JSON-RPC endpoint name `default` remains a method lookup key. Existing table profiles can still generate per-operation suffixes. Inspect the assembled routes before changing clients.

The four declaration namespaces are `tigrbl_core._spec.serialization`, `framing`, `bindings` and `protocols` under the same parent. The public authoring classes are also available through `tigrbl`. Old binding imports remain resolvable. Existing `JsonRpcFramingSpec` and `NdjsonFramingSpec` declarations keep their inferred WS tokens.

## A record on a byte stream

```python
from tigrbl_core._spec import JsonCodecSpec, LengthPrefixedFramingSpec, RecordSpec
from tigrbl_atoms.atoms.framing.records import RecordPlan

spec = RecordSpec(JsonCodecSpec(), LengthPrefixedFramingSpec(width=4))
plan = RecordPlan.link(spec)
wire = plan.encode({"id": 1})
reader = plan.reader()
assert reader.feed(wire[:3]) == []
assert reader.feed(wire[3:] + wire, final=True) == [{"id": 1}, {"id": 1}]
```

Create one reader per direction per stream. Call `feed` with `final=True` on normal completion. Discard an aborted reader. A whole-message or datagram reader requires a complete carrier message per call. Use the multipart adapter for MIME bodies. The existing frame codec API continues to wrap ASGI events and JSON-RPC envelopes. A record plan handles value encoding and boundaries only.

Core declarations have no optional serializer dependencies. Install the matching facade extra for `msgpack`, `cbor`, `protobuf` or `fixed`. Protobuf requires a complete binary FileDescriptorSet and fully qualified message name. The fixed layout provider uses explicit endian order and scalar fields. Native linking currently fails for these record plans. Python is the supported target.

## Wire selection and application state

```python
from tigrbl import (
    BindingCapabilities, JsonRpcProtocolSpec, SessionRoutes, SubprotocolSpec,
    WebTransportBindingSpec, WsBindingSpec,
)

def with_protocols(app):
    ws = WsBindingSpec(proto="wss", protocol=JsonRpcProtocolSpec())
    wt = WebTransportBindingSpec(
        subprotocols=(SubprotocolSpec("example.rpc.v1", JsonRpcProtocolSpec()),)
    )
    capabilities = BindingCapabilities(
        carriers=("wss", "webtransport"),
        streams=("client:bidirectional",),
        negotiation=True,
    )
    return SessionRoutes(app, [ws, wt], capabilities)
```

This opt-in adapter accepts literal paths. Supply actual carrier capabilities. Pass the resulting object directly to the server, or preserve its `webtransport_protocol_routes` attribute on any outer wrapper. Tigrcorn uses these pure selection callbacks before producing the HTTP/3 CONNECT response. The illustrated WT token is a private agreement for the example. An ordinary tokenless control route needs no new offer.

The inner ASGI app still owns authorization, lifecycle acceptance and its operation handlers. It can read `scope["state"]["tigrbl.protocol"]`, `tigrbl.selected_protocol` and `tigrbl.factories`. A selected plan exposes immutable records by role. WS acceptance checks the selected token. The WT scope exposes the actual offers and confirmed selection under `ext.webtransport`. A server that cannot confirm a required selection cannot run that mapping. A synchronous pre-CONNECT selector must perform no blocking work.

The stream factory state supports reservation, expiration, cancellation, attachment, incremental input and idempotent release. Match the stream to its declared role before attaching it. Trigger creation, announcements, deadlines and transport I/O still require an adapter. In Tigrcorn a negotiated server uni open reserves a local ID. The peer observes the stream on first write. Check `supports_server_uni_open` before using the optional `webtransport.stream.open` effect. Correlate `opened` or `open_failed` using the request ID. The standalone extension schema is separate from the standard event classifier. Server-created bidirectional streams are not offered.

## Persistence and extensions

Use `PortableSpecs().dumps(spec)`, `.loads(data)` and `.fingerprint(spec)` for the supported data-only spec graph. Supply third-party classes explicitly, for example `PortableSpecs({"example.agentbus@1": AgentBusProtocolSpec})`. This format uses a closed type table. Legacy Python-path serde remains for trusted historic graphs. Portable decoding does not authorize execution of a graph.

Call an extension's `registration()` and pass the returned mapping in the binding's `subprotocols` tuple. The exact token selects the protocol. With multiple versions the default is server order. Client preference is available through `NegotiationSpec(preference="client")`.

| Extra | Implemented | Remaining |
|---|---|---|
| agentbus | Session roles, control and work records, upload and artifact streams, legacy envelope helpers | Integrate the existing browser and agent runtime with role announcements, cancellation and fanout |
| haptics | Binary pulse layout, control stream and 16-byte datagram plan | Browser encoder, device policy, peer qualification and migration of legacy JSON patterns |
| graphql-transport-ws | JSON records, initialization and subscription ID state | Executor integration, deadlines, authentication, independent client |
| mqtt | Binary packet assembly and limited MQTT 5 clean-session QoS 0 handling | Broker delivery, keep-alive scheduling, broader MQTT support and independent client |
| moqt | Draft 23 token, vi64, bounded control records and first-SETUP ordering | Full setup, track requests, media objects, subscriptions, flow control and peer qualification. Linking is deliberately unavailable. |

All extensions are experimental. Enabling an extra makes its provider available. It does not add routes or change live wire formats. Do not claim conformance from registration or local round trips alone.
