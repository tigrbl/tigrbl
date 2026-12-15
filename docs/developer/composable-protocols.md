# Using composable records and session bindings

This guide covers the Python implementation of the [protocol proposal](../proposals/composable-codecs-framing-bindings-and-subprotocols.md). Use the updated workspace lock. The new package versions are local development versions.

## Execution boundaries

Declare a session as an operation with a binding and a handler such as WebSocketSession from tigrbl. Mounting a router prefixes the operation bindings. Inspect those bindings through the route operations table. The separate websocket_routes registry and RuntimeWebSocket adapter have been removed.

The runtime forwards ASGI inputs and executes the selected chain. The kernel selects ingress, composes catalog atoms with operation hooks, links providers and owns session continuation and cleanup. Replacing the compiled plan invalidates its route indexes. A direct unary endpoint receives the original scope including headers and extensions. The optional SessionRoutes adapter passes a child scope with isolated state to the downstream app.

### Following a bound operation

1. The kernel selects a binding from the scope. For a managed JSON-RPC session it resolves the method within the transport and mounted path using the compiled rpc_methods index. A method exposed only on HTTP is unavailable on that session.
2. Transport atoms receive events. Record atoms deframe and deserialize the input. The linked application frame validates the envelope. Partial records wait for more bytes without invoking the operation.
3. The binding selects the compiled operation and its hooks directly. The carrier handles the session without running the model handler or calling the public router RPC API. Composition removes only matching catalog injections at shared boundaries. Explicit repeated hooks retain their order and count.
4. A transaction-free handler can supply the operation result directly. Transactional create operations still run persistence. The operation shapes and masks its output. The application frame wraps staged operation errors and results when a reply is required, then record atoms serialize and frame it. POST_RESPONSE runs after finalization and before sending. A notification produces no reply.
5. The kernel continues receiving or terminates the session. Session cleanup and stream factory ownership live in tigrbl_kernel.session_lifecycle and tigrbl_kernel.stream_factory. WebTransport buffering lives in tigrbl_atoms.atoms.transport.webtransport_reader, with continuation in tigrbl_kernel.webtransport_session_plan.

### Framing layers and migration

| Layer | Responsibility | Public entry point |
|---|---|---|
| 010 core | Declarations and capabilities | `tigrbl_core._spec.framing.record` and `tigrbl_core._spec.framing.application` |
| 011 codecs | Serialization | `tigrbl_codecs.link_codec` |
| 012 record framing | Byte boundaries, buffering and byte limits | `link_record_framing` |
| 013 application framing | JSON-RPC values, binary application frames, multipart containers and SSE events | `link_application_framing` |
| 014 framing | Composition, registration, discovery, presets and legacy adapters | `tigrbl_framing.link_record` |
| 015 protocols | Public protocol facade | `tigrbl_protocols` |

Existing distribution names are unchanged. Import `RecordPlan` and `RecordReader` from `tigrbl_framing`. The old atoms module re-exports those types. Pass `record_framing=` to `RecordSpec`. The old `framing=` argument and old saved declarations still load with a deprecation warning. Positional declarations retain their original order.

Use `link_record(ndjson_record())` for incremental newline-delimited JSON. The existing NDJSON batch adapter retains its empty-line and CRLF behavior. Use `link_application_framing` directly for multipart, SSE and binary application frames. These providers manage their own wire representation. Only a bidirectional value envelope can wrap the serialization step of a composed record.

Use a `FramingRegistry()` for compiler-local providers. Call `register_record_framing(spec_type, provider)` or `register_application_framing(spec_type, provider)` on that registry, then pass `registry=` to `link_record` or the kernel's `link_session`. Module-level registration affects subsequent default links. Existing bound functions retain their original providers.

Discovery is opt-in. Call `registry.discover()` to load installed entry points from `tigrbl.framing.record` and `tigrbl.framing.application`. Each entry point loads a zero-argument factory that returns a spec class and a provider. Each provider declares `CAPABILITIES` and implements `link`. Duplicate registrations fail before discovery publishes any changes. Only discover packages you trust.

### JSON-RPC records

Use `tigrbl_codec_json` to serialize JSON and `tigrbl_framing_jsonrpc` to prepare and validate JSON-RPC envelopes. Replace `JsonRpcCodecSpec()` and `tigrbl_codec_jsonrpc` with the composed record below. The retired codec is retained in layer 990 for source reference and was never published.

```python
from tigrbl_core._spec import JsonRpcFramingSpec, LengthPrefixedFramingSpec
from tigrbl_framing import link_record

envelope = JsonRpcFramingSpec()
message = link_record(envelope.record())
control = link_record(envelope.record(LengthPrefixedFramingSpec()))
request = {"method": "ping", "id": 1}
assert message.encode(request) == control.encode(request)[4:]
```

The record declares a JSON codec, a byte boundary and an optional application frame. Link the provider once. Create a reader and bound writer per stream direction. On ingress, extract complete records, deserialize each body and validate each envelope. On egress, prepare the envelope, serialize it and apply the byte boundary. Plain JSON records omit the application frame.

### JSON-RPC envelope ownership and migration

Import `result_response`, `error_response`, `error_envelope`, `prepare_jsonrpc` and `validate_jsonrpc` from `tigrbl_framing_jsonrpc`. The layer 015 `tigrbl_protocols` facade re-exports those same functions for existing callers. Replace imports from `tigrbl_protocol_jsonrpc` with the framing provider. The former standalone package had no independent execution behavior and was archived in layer 990 before its first release.

```python
from tigrbl_framing_jsonrpc import result_response, error_response

success = result_response({"ok": True}, request_id=0)
failure = error_response(-32601, "Method not found", request_id="b")
```

The builders wrap the supplied ID and payload. The linked invocation provider supplies the reply policy and maps dispatch failures to envelopes. `error_response` omits data when given `None`. Use `error_envelope` with an existing error mapping to preserve explicit JSON null and extension fields.

### Where JSON-RPC behavior runs

Paths below are relative to `tigrbl_atoms/atoms` for layer 040 and `tigrbl_kernel` for layer 045.

| Stage | Owner | Behavior |
|---|---|---|
| Binding compilation | 045 `application_protocol.py`, `protocol_chains/http_unary.py` | Select the 2.0 preset, HTTP binding, WebSocket message boundary or WebTransport length-prefixed bidirectional control stream. |
| HTTP ingress | 040 `transport/asgi/_asgi_jsonrpc.py`, `ingress/route.py`, `dispatch/binding_parse.py` | Resolve configured endpoints, select method and bind parameters. |
| HTTP execution | 045 `ingress.py` and 040 `ingress/jsonrpc_batch.py` | Branch to unary or batch execution. Both HTTP batch entry points use the same child request loop. It carries item identity and collects nonempty responses. |
| WebSocket invocation | 045 `protocol_chains/messages.py` and 040 `session/invocation.py` | Resolve operation targets, correlate IDs, construct invocation context, run operations, translate errors, filter replies and collect batch results. |
| WebTransport invocation | 045 `webtransport_selection.py` and 040 `session/control_records.py` | Select targets from the control record, retain the request ID and project replies onto the bound writer. |
| HTTP egress | 040 `response/error_to_transport.py`, `egress/envelope_apply.py`, `egress/to_transport_response.py`, `egress/asgi_send.py` | Choose HTTP and RPC status, map errors, preserve existing envelopes and emit responses or stream notifications. |

### Linking an invocation frame

A value provider can return a `StructuredFraming` with an optional
`InvocationFraming`. The linked `RecordPlan.application` retains the provider.
The same provider validates each decoded message and prepares the response before
serialization. Plain records, containers and binary frames do not need an
invocation contract.

| Callback | Contract |
|---|---|
| `selector(value)` | Return a binding-local key or `None` for an invalid request. |
| `payload(value)` | Return operation input. Raise `ValueError` for invalid parameters. |
| `correlation(value)`, `expects_reply(value)` | Keep the correlation value independent of reply policy. An omitted JSON-RPC ID suppresses the reply. Explicit null and zero remain valid IDs. |
| `batch(value)` | Return an iterable of items or `None` for a single message. |
| `result(value, key)`, `error(error, key)` | Build success and staged-error frames. |
| `failure(reason, value=None, *, data=None)` | Translate decode, invalid, unresolved, parameters and internal failures. |

For WebSocket sessions, `bind_session_handler` accepts a linked `record`,
a transport-local `selector_index` and a `text` flag. The JSON-RPC preset
keeps the existing `rpc_methods` index. Explicit records default to `methods`.
The kernel looks up the selector within the mounted path, binds the operation,
and retains ownership of database cleanup, tracing and session lifetime.
The compatibility HTTP JSON-RPC endpoint dispatches a child request for each
batch item to preserve middleware and identity. The compatibility WebTransport
control stream accepts length-prefixed records and legacy unframed messages.

The compiler in `boundaries.py` only replaces a known sequence of built-in
steps. Custom steps retain their declared ordering. The trusted atom catalog
supplies optional lowering functions through `AtomCompilationSpec`. Tracing
retains separate frame and header events. Catalog labels and request values
never supply executable compiler source.

### Mounting one operation on three carriers

Declare `invocation_selector` alongside a `RecordSpec` to opt into dispatch by
application frame. For example, given a registered `command` frame whose
selector reads `action`, these bindings expose one operation as `echo`.

```python
from tigrbl import WebTransportBindingSpec, WsBindingSpec
from tigrbl_core._spec import HttpRestBindingSpec, framing
from tigrbl_core._spec.serialization import JsonCodecSpec

whole = framing.RecordSpec(JsonCodecSpec(), framing.WholeMessageFramingSpec(),
                           application_frame=command)
stream = framing.RecordSpec(JsonCodecSpec(), framing.LengthPrefixedFramingSpec(),
                            application_frame=command)
bindings = (
    HttpRestBindingSpec(proto="http.rest", methods=("POST",), path="/cmd",
                        record=whole, invocation_selector="echo"),
    WsBindingSpec(path="/ws", record=whole, invocation_selector="echo"),
    WebTransportBindingSpec(path="/wt", profile="bidi_stream", record=stream,
                            invocation_selector="echo"),
)
```

Pass `bindings` to `OpSpec`. Each exact mount has a local selector table.
Operations sharing it must declare distinct names and the same record and
carrier settings. A selector cannot invoke an operation from another mount.
The record plan supplies the decoder, invocation callbacks and writer. The
shared dispatcher runs the selected operation for each item, preserves reply
order and omits notifications. HTTP middleware runs once per request.

HTTP takes a single bounded whole message and returns `application/octet-stream`,
204 for no reply, 400 for malformed encoding or 413 for an oversized body.
WebSocket and bidirectional WebTransport use record lifetime. WebTransport
accepts fragmented and coalesced records. A malformed complete body invokes
`failure("decode")`. Invalid stream boundaries still terminate the reader.
Omitting `invocation_selector` on a socket or stream preserves raw record
handling. Legacy JSON-RPC bindings retain their existing wire conventions.

See `pkgs/210_tests/tigrbl_tests/benchmarks/invocation_frames.py` for the
provider registration and a runnable app. With the MessagePack and CBOR
providers installed, run that script with `--blocks 12 --items 50` to compare
the same echo operation over all three carriers. Timings cover in-process
ASGI execution with pre-encoded requests. Each block checks every reply byte.

Run `python pkgs/210_tests/tigrbl_tests/benchmarks/frame_composition.py`
to measure codec and record round trips. Run `tigrbl_execution_ladder.py --hooks`
in the same directory for in-process ASGI timings. These measure different work.

Choose StreamRecordFramingSpec for raw chunks in a RecordSpec and StreamFramingSpec for legacy HTTP streaming bindings.

### Migrating internal imports

| Previous runtime surface | Owner |
|---|---|
| tigrbl_runtime.channel and tigrbl_runtime.channel.asgi | tigrbl_atoms.atoms.transport.asgi |
| tigrbl_runtime.channel.capabilities | tigrbl_kernel.opchannel_capabilities |
| tigrbl_runtime.lowering_services.build_websocket_jsonrpc_session_handler | tigrbl_kernel.protocol_chains.websocket.build_websocket_jsonrpc_session_handler with an explicit adapter= for standalone use. Managed bindings use the compiled index. |
| Executor route caches and protocol selection methods | tigrbl_kernel.packed_selectors.PackedSelectors and tigrbl_kernel.ingress |

## Choosing a binding

| Binding | Default local path |
|---|---|
| HTTP or HTTPS JSON-RPC | `/rpc` |
| WS | `/ws` |
| WSS | `/wss` |
| WebTransport | `/wt` |

Pass an explicit `path` to override the default, including `"/"`. WS and WSS paths follow the declared protocol. The HTTP JSON-RPC endpoint name `default` remains a method lookup key. Existing table profiles can still generate per-operation suffixes. Inspect the assembled routes before changing clients.

The four declaration namespaces are `tigrbl_core._spec.serialization`, `framing`, `bindings` and `protocols` under the same parent. The public authoring classes are also available through `tigrbl`. Old binding imports remain resolvable. Existing `JsonRpcFramingSpec` and `NdjsonFramingSpec` declarations keep their inferred WS tokens.

## Standalone framing providers

Install `tigrbl-framing` for the built-in registry and all providers. A provider can also be installed directly, for example `tigrbl-framing-length-prefixed`. Each provider exposes `link(spec)` and `CAPABILITIES`. Providers depend on the shared `tigrbl-framing-base` contracts and core declarations. The base has no provider dependencies. The registry is fixed at import time.

| Provider package | Declaration | Behavior |
|---|---|---|
| `tigrbl_framing_whole_message` | `WholeMessageFramingSpec` | A complete carrier message per feed |
| `tigrbl_framing_datagram` | `DatagramFramingSpec` | A bounded datagram per feed |
| `tigrbl_framing_stream` | `StreamRecordFramingSpec` | Forward individual chunks |
| `tigrbl_framing_fixed_size` | `FixedSizeFramingSpec` | Accumulate a fixed number of bytes |
| `tigrbl_framing_length_prefixed` | `LengthPrefixedFramingSpec` | Configurable prefix width and byte order |
| `tigrbl_framing_varint_length` | `VarintLengthFramingSpec` | ULEB128 or QUIC lengths |
| `tigrbl_framing_delimiter` | `DelimiterFramingSpec` | Split on a byte sequence |
| `tigrbl_framing_multipart` | `MultipartFramingSpec` and the REST multipart declarations below | Incremental multipart trees with named leaf codecs |
| `tigrbl_framing_ndjson` | `NdjsonFramingSpec` | Encode and decode complete sequences of JSON lines |
| `tigrbl_framing_sse` | `SseFramingSpec` | Encode event fields. Concrete event streams use the multiline event encoder |
| `tigrbl_framing_app_frame` | `AppFrameFramingSpec` | Versioned binary frames with a kind, flags and an incremental decoder |

The first seven providers support `RecordPlan`. The plan links once, then creates a fresh framer for each reader. The existing `Framer(spec)` API delegates to these same providers. For structured formats use `link_framing` directly. Check `capabilities.supports_decode` before decoding. The multipart and app-frame adapters also expose `new_decoder()`.

```python
from tigrbl_core._spec import MultipartFramingSpec
from tigrbl_framing import link_framing

form = link_framing(MultipartFramingSpec(boundary="Batch42"))
wire = form.encode({"parts": [{"name": "title", "content": "Report"}]})
assert form.decode(wire)["parts"][0]["content"] == b"Report"
```

### Migrating framing imports

Import framing names from `tigrbl_core._spec.framing`. Importing `tigrbl_core._spec.framing.compatibility` emits a `DeprecationWarning`. Replace the module path and keep the same symbol. For example, use `from tigrbl_core._spec.framing import JsonRpcFramingSpec`. Existing binding declarations keep their class identity.

For HTTP and HTTPS REST bindings, import the following declarations from `tigrbl` and supply an instance as `framing`.

| Binding selector | Declaration |
|---|---|
| `multipart/form-data` | `MultipartFormDataFramingSpec()` |
| `multipart/mixed` | `MultipartMixedFramingSpec()` |
| `multipart/related` | `MultipartRelatedFramingSpec()` |
| `multipart/alternative` | `MultipartAlternativeFramingSpec()` |

The selectors share the multipart provider. They describe MIME boundaries and part order. Applications interpret relationships and choose among alternatives. For configurable multipart records, use `MultipartFramingSpec(media_type="multipart/mixed")` with `MultipartPartSpec` and `MultipartLimitsSpec` as needed. The structured spec accepts other multipart subtypes as well.

### Incremental and nested multipart

`MultipartPartSpec` matches a part's disposition name. The linker resolves each declared codec once. All matching occurrences use that codec, in wire order. An undeclared leaf stays as bytes even when its header says `application/json`. To require a particular media type, set `content_type` on the part rule. A nested rule takes a child `MultipartFramingSpec` in place of a codec.

```python
from tigrbl import (
    BytesCodecSpec, JsonCodecSpec, TextCodecSpec,
    MultipartFramingSpec, MultipartLimitsSpec, MultipartPartSpec,
)
from tigrbl_framing import link_framing

attachments = MultipartFramingSpec(
    media_type="multipart/mixed",
    parts=(
        MultipartPartSpec("caption", codec=TextCodecSpec()),
        MultipartPartSpec("image", codec=BytesCodecSpec()),
    ),
)
spec = MultipartFramingSpec(
    parts=(
        MultipartPartSpec("metadata", codec=JsonCodecSpec(),
                          content_type="application/json", max_bytes=4096),
        MultipartPartSpec("attachments", multipart=attachments),
    ),
    limits=MultipartLimitsSpec(max_parts=12, max_depth=2),
)
form = link_framing(spec)
wire = form.encode({"parts": [
    {"name": "metadata", "content": {"id": 42}},
    {"name": "attachments", "parts": [
        {"name": "caption", "content": "Sensor image"},
        {"name": "image", "filename": "capture.bin", "content": b"\x00\xff"},
    ]},
]})

reader = form.new_decoder(content_type=wire["content_type"])
body = wire["body"]
parts = []
for offset in range(0, len(body), 17):
    parts.extend(reader.feed(body[offset:offset + 17]))
parts.extend(reader.finish())
assert parts[0]["content"] == {"id": 42}
assert parts[1]["parts"][1]["content"] == b"\x00\xff"
```

Create one reader per body. With a fixed boundary, `new_decoder()` needs no argument. Otherwise pass the incoming `content_type` or `boundary`. Encoding generates a boundary for each container when none is supplied. Conflicting or reused ancestor boundaries fail validation. The compatibility helpers `encode_multipart` and `decode_multipart` still accept whole payloads with per-message boundaries.

`feed` returns completed top-level parts. A leaf buffers until its delimiter arrives so the codec can decode the full value. Child readers parse nested bytes as they arrive and collect completed children under the parent's `parts` key. Encoding, `decode` and the HTTP request form helpers still materialize complete bodies. Use the incremental reader directly for streaming sources.

Call `finish()` or pass `final=True` on the last feed to detect truncation. Call `abort()` when abandoning a reader. A failed, finished or aborted reader is closed. For an async iterable of byte chunks, `async for part in reader.iter_parts(chunks)` handles completion and cleanup. If you stop iteration early, close the generator with `contextlib.aclosing`. Previously emitted parts cannot be recalled if a later part fails validation.

Default limits apply to encoding and decoding. The root counts as depth one. Nested containers count as parts and contribute their wire bytes to the enclosing part limit. Counts include all descendants. A per-part `max_bytes` can tighten the inherited limit. Exceeding a limit raises `MultipartLimitError`, a `ValueError` subclass. These limits apply to wire sizes and do not bound the memory expansion of decoded application values.

| Limit | Default |
|---|---|
| Total body | 64 MiB |
| Individual part body | 16 MiB |
| Headers per part | 16 KiB |
| Parts across the tree | 1,024 |
| Depth | 8 |

## A record on a byte stream

```python
from tigrbl_core._spec import JsonCodecSpec, LengthPrefixedFramingSpec, RecordSpec
from tigrbl_framing import link_record

spec = RecordSpec(JsonCodecSpec(), LengthPrefixedFramingSpec(width=4))
plan = link_record(spec)
wire = plan.encode({"id": 1})
reader = plan.reader()
assert reader.feed(wire[:3]) == []
assert reader.feed(wire[3:] + wire, final=True) == [{"id": 1}, {"id": 1}]
```

Create one reader per direction per stream. Call `feed` with `final=True` on normal completion. Discard an aborted reader. A whole-message or datagram reader requires a complete carrier message per call. Use the multipart adapter for MIME bodies. The existing frame codec API continues to wrap ASGI events and JSON-RPC envelopes. A record plan can also apply the declared application frame.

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
| mqtt | Binary packet assembly and limited MQTT 5 clean-session QoS 0 handling | Broker delivery, keep-alive scheduling, broader MQTT support and independent client |
| moqt | Draft 23 token, vi64, bounded control records and first-SETUP ordering | Full setup, track requests, media objects, subscriptions, flow control and peer qualification. Linking is deliberately unavailable. |

All extensions are experimental. Enabling an extra makes its provider available. It does not add routes or change live wire formats. Do not claim conformance from registration or local round trips alone.

## Application control and stream operations

Layer 060 supplies two packages. Use `from tigrbl import ops` for the public
factories. Both produce internal custom operations with persistence skipped
and HTTP, RPC and method exposure disabled.

| Factory | Supported operations |
|---|---|
| `ops.control(name, hooks=())` | ack, nack, ping, pong, error, close_session |
| `ops.stream(name, hooks=())` | open_bidi_stream, open_unidi_stream, create_stream, accept_stream, reject_stream, bind_stream, close_stream, reset_stream, cancel_stream, read_stream, write_stream, finish_stream, stop_sending, pause_stream, resume_stream, grant_credit |

AgentBus and haptics use length-prefixed JSON on their control stream.
After admission, pass bytes from an attached control stream to the extension.
This example binds a hook to the ping handler.

```python
from tigrbl import Table, bind, ops
from tigrbl_core._spec.hook_spec import HookSpec
from tigrbl_core._spec.hook_types import HookPhase
from tigrbl_runtime.executors.kernel_executor import invoke_op
from tigrbl_subprotocol_agentbus import receive_control

class Controls(Table):
    ping = ops.control("ping", hooks=(HookSpec(HookPhase.PRE_HANDLER, audit_ping),))
    pong = ops.control("pong")
    ack = ops.control("ack")
    nack = ops.control("nack")
    error = ops.control("error")

bind(Controls)

async def handle_control(scope, stream_id, data, final=False):
    async def invoke(alias, payload):
        return await invoke_op(
            model=Controls, alias=alias, ctx={"scope": scope, "payload": payload}
        )

    return await receive_control(
        scope["state"]["tigrbl.factories"], stream_id, data, invoke=invoke, final=final
    )
```

Supply your own `audit_ping(ctx)` before defining the class. Passing `invoke`
runs the bound operation lifecycle. Omitting it calls the shared handlers directly
without hooks. The helper returns results in record order and never sends them.
Only a ping needs a pong reply. Check correlation ownership and outcome policy
in the application before updating delivery state. A transport ACK alone cannot
establish application acceptance or persistence.

## Stream lifecycle

Use `ops.stream("create_stream")` to reserve a declared role. Choose
`ops.stream("open_bidi_stream")` or `ops.stream("open_unidi_stream")` explicitly.
Both emit the carrier action `open_stream` with the selected direction. The WebTransport adapter depends on the control and
stream packages. It translates the requested direction and initiator into a
lane and tags session close commands for the carrier. The existing
`ops.open_bidi_stream()`, `ops.open_unidi_stream()`, `ops.close_stream()` and
`ops.close_session()` factories retain their original WebTransport behavior.
Use `ops.control("close_session")` for a portable close intent. It is never
automatically registered as a peer message.

For example, after the binding admits a client control stream, direct
application calls can decode a request and encode a final response.

```python
from tigrbl_ops_stream import StreamOperations

streams = StreamOperations(scope["state"]["tigrbl.factories"])
streams.create_stream("r1", "control", "primary", initiator="client")
streams.accept_stream("r1", stream_id)
streams.bind_stream(stream_id, "primary")
messages = streams.read_stream(stream_id, received_bytes, final=True)
reply_bytes = streams.write_stream(stream_id, {"type": "pong"})
finish = streams.finish_stream(stream_id)
```

Send the returned bytes before applying the finish command through the
binding. A peer FIN keeps the response direction open on bidirectional
streams. Use `stop_sending` to stop the receiving direction. Reject or cancel
pending requests by request ID. Close, cancel or reset active streams by
stream ID. The session owner expires pending reservations on its monotonic
clock and closes late physical allocations.

Pause and resume gate outbound encoding. The first positive credit grant
switches that stream from unlimited writes to counted writes. Each successful
record encoding consumes one credit. This policy is independent of QUIC
flow control and delivery acknowledgements.

MQTT maps application ping to PINGRESP and keeps its own packet rules. MOQT
uses a managed control reader while retaining its draft parser and existing
linking restriction. WebSocket control frames and QUIC acknowledgements stay
with the carrier.

## Cross-repository verification

The [protocol conformance suite](../../pkgs/210_tests/tigrbl_tests/tests/conformance/README.md)
runs Tigrbl on Tigrcorn with a matching tigr-asgi-contract build. It exercises
independent clients, Chrome, protocol negotiation, wire formats and rejection paths.

For raw WebTransport streams without event framing, a compiled text or bytes
binding treats FIN as the end of a single payload. The session permits up to
3 MiB of pending raw data across those streams. A reset discards that stream's
pending bytes. A datagram preserves its own boundary. RPC operations continue
to use their declared control records.
