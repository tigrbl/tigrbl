# Composable codecs, records and application protocols for Tigrbl

Proposal for review · 12 December 2026 · Tigrbl, tigr-asgi-contract and Tigrcorn

**Decision requested.** Adopt four declarative families in `010_core`, independently reusable implementations below `040_atoms`, and optional protocol distributions in `091_subprotocols`. Compile each negotiated session into a set of executable message, stream and datagram plans. Keep common JSON-RPC mappings in the main suite. Use AgentBus and Haptics as the first two extension migrations.

This draft describes a target. It makes no release, conformance or deployment claim. Proposed names and examples are design contracts for implementation and review. Existing ADRs and specifications remain authoritative until superseded.

## Contents

1. [Scope and current constraints](#1-scope-and-current-constraints)
2. [Package boundaries](#2-package-boundaries)
3. [The four families in layer 010](#3-the-four-families-in-layer-010)
4. [Serialization](#4-serialization)
5. [Record framing](#5-record-framing)
6. [Transport bindings and paths](#6-transport-bindings-and-paths)
7. [Application protocols and negotiation](#7-application-protocols-and-negotiation)
8. [Sessions, streams and factories](#8-sessions-streams-and-factories)
9. [Worked declarations](#9-worked-declarations)
10. [Capabilities and compilation](#10-capabilities-and-compilation)
11. [Atoms and runtime execution](#11-atoms-and-runtime-execution)
12. [Shared contract and server changes](#12-shared-contract-and-server-changes)
13. [The 091 extension suite](#13-the-091-extension-suite)
14. [Compatibility and public imports](#14-compatibility-and-public-imports)
15. [Delivery and rollback](#15-delivery-and-rollback)
16. [Qualification and acceptance](#16-qualification-and-acceptance)

## 1. Scope and current constraints

A developer should be able to change a CBOR telemetry stream to MessagePack without rewriting stream allocation, or move a JSON-RPC operation from HTTP to a persistent session without duplicating the operation. A protocol can restrict these choices. For instance, JSON-RPC 2.0 requires JSON. An arbitrary binary RPC envelope needs a different protocol identity.

| Decision | Owner | Example |
|---|---|---|
| How does a typed value become bytes? | Serialization codec | CBOR |
| How do bytes become complete records? | Record framer | Four-byte length prefix |
| What does each record mean? | Application protocol | Invoke, cancel or complete |
| What agreement did the peers select? | Subprotocol mapping | `agentbus.v1` |
| Who opens a stream, and how does the peer identify it? | Protocol session and factory | One client-created work stream per invocation |
| Where does the session attach? | Transport binding | WebTransport on `/wt` |
| Who allocates physical streams and encodes wire frames? | Transport server | Tigrcorn HTTP/3 handler |

### Baseline to preserve

* [binding_spec.py](../../pkgs/010_core/tigrbl_core/tigrbl_core/_spec/binding_spec.py) combines framing, transport-specific declarations, normalization, exchange checks, event keys and projection. [Table profiles](../../pkgs/010_core/tigrbl_core/tigrbl_core/_spec/table_profile_bindings.py) currently generate operation suffixes for WS and WT.
* [The frame registry](../../pkgs/040_atoms/tigrbl_atoms/tigrbl_atoms/atoms/framing/codec.py) has 15 entries. Its WebSocket adapters return ASGI events. Raw binary and bytes both normalize bytes-like data. SSE is encode-only.
* [WebTransport records](../../pkgs/040_atoms/tigrbl_atoms/tigrbl_atoms/atoms/framing/webtransport_records.py) use a four-byte network-order unsigned length and a 3 MiB body ceiling. [The session plan](../../pkgs/045_kernel/tigrbl_kernel/tigrbl_kernel/webtransport_session_plan.py) keeps decoder state across reads.
* [WebSocket lifecycle decisions](../architecture/websocket-realtime-lifecycle-decisions.md) require structural open and close, operation-level transactions, compiled dispatch, real framing atoms and hook-owned domain finalizers. Preserve these invariants.
* [ADR-1198](../../.ssot/adr/ADR-1198-webtransport-control-plane-ops-semantic-commands.yaml) defines stream operations as semantic commands. [SPEC-2207](../../.ssot/specs/SPEC-2207-webtransport-session-control-stream-kernel-plan.yaml) requires incremental control records, nonterminal replies and cleanup scoped to the affected stream.
* The sibling `haptic_demo` uses JSON pulse datagrams and JSON control messages. Its device adapters belong to the browser application. The sibling `wt-agentbus` already defines message kinds, envelopes and stream roles. Neither existing demo establishes the new negotiated wire format.

Out of scope are FlatBuffers, wholesale replacement of the transport servers, changes to business-operation identity, a general MQTT broker, a GraphQL execution engine and a media encoder. Keep future providers possible through explicit registration.

## 2. Package boundaries

| Tier | Target ownership | Dependency constraint |
|---|---|---|
| 000–002 | Existing shared types, spec and model infrastructure | Preserve existing direction |
| 010_core | All built-in declarations, composition rules, normalized metadata and stable identifiers | Importable without optional codecs, ASGI server, database or extensions |
| 011_codecs | Pure value serializers and provider descriptors | Core and optional serialization libraries only |
| 012_framing | Pure incremental byte framing and limits | No application dispatch or socket state |
| 013_protocols | Built-in envelope validation, correlation rules and protocol state transitions | Lower tiers only |
| 020–030 | Existing base classes and ORM | No serialization vendor coupling |
| 040_atoms | Executable transformations and transport effects | Resolve implementations through compiled references |
| 045_kernel | Compile and link paths, offers, protocol state machines, streams and operation dispatch | No imports of specific 091 packages |
| 050_runtime | Execute linked plans, maintain live per-session and per-stream state | No application policy selection |
| 060_ops | Reusable semantic operations including WT control commands | No direct QUIC allocation |
| 070_concrete / 080_facade | Table, decorator, router and app lowering, public authoring surfaces | Same normalization for every entry point |
| 090_engines | Existing storage providers | Independent of protocol extensions |
| 091_subprotocols | Optional application-specific protocols and transport mappings | Depend on published public contracts in earlier tiers |
| 110 / 130 / 150 / 170 / 210 | Backend, frontend, client, examples and tests | Consume exported descriptors and fixtures |

Proposed package layout below atoms, following the numbered monorepo convention. Use separate wheels where dependencies or release cadence differ. Keep small standard-library implementations together.

```text
pkgs/
  011_codecs/
    tigrbl_codecs/            # provider interfaces, JSON, text, raw bytes
    tigrbl_codec_msgpack/
    tigrbl_codec_cbor/
    tigrbl_codec_protobuf/
    tigrbl_codec_fixed/
  012_framing/
    tigrbl_framing/           # boundaries, buffers, multipart, limits
  013_protocols/
    tigrbl_protocols/         # REST conventions, JSON-RPC, SSE
  040_atoms/tigrbl_atoms/
  091_subprotocols/           # see section 13
```

Add these globs to the [workspace manifest](../../pyproject.toml), update package indexing, dependency sources, lockfile, build matrix and release inventories together. Verify fresh isolated wheel installs. Expose optional extras for msgpack, cbor, protobuf, fixed and individual 091 packages. A core-only installation must deserialize and inspect declarations even when their provider is absent.

## 3. The four families in layer 010

All declarations below ship in **one** `tigrbl_core` distribution. Paths are relative to `pkgs/010_core/tigrbl_core/tigrbl_core/_spec/`. The tree groups files by responsibility. Leave unrelated application, table, engine and schema declarations in place.

```text
_spec/
  __init__.py                       # lazy public exports
  serde.py  registry.py             # shared infrastructure
  binding_spec.py                   # legacy import and serialized-path bridge
  serialization/
    __init__.py  codec_spec.py  capabilities.py
    json_spec.py  text_spec.py  bytes_spec.py
    msgpack_spec.py  cbor_spec.py  protobuf_spec.py  fixed_layout_spec.py
    registry.py  validation.py
  framing/
    __init__.py  record_framing_spec.py  record_spec.py  capabilities.py
    whole_message_spec.py  length_prefixed_spec.py  varint_length_spec.py
    delimiter_spec.py  fixed_size_spec.py  stream_spec.py
    datagram_spec.py  multipart_spec.py  compatibility.py
    registry.py  validation.py
  bindings/
    __init__.py  binding_spec.py  capabilities.py
    http_spec.py  websocket_spec.py  webtransport_spec.py
    message_spec.py  datagram_spec.py  exchange.py  paths.py  profiles.py
    normalization.py  projection.py  registry.py  validation.py
  protocols/
    __init__.py  protocol_spec.py  subprotocol_spec.py  capabilities.py
    negotiation_spec.py  protocol_session_spec.py  message_spec.py
    envelope_spec.py  dispatch_spec.py  correlation_spec.py
    stream_spec.py  stream_factory_spec.py  datagram_spec.py
    registry.py  validation.py
    builtin/
      __init__.py  rest_spec.py  jsonrpc_spec.py  sse_spec.py
  transport_stack.py  table_profile_bindings.py  table_profile_spec.py
  app_spec.py  router_spec.py  table_spec.py  op_spec.py  path_spec.py
  engine_session_spec.py  session_spec.py
```

**Composition order.** Serialization and boundary declarations are independent. `RecordSpec` joins them. Protocol messages and stream roles reference records. Factories reference stream roles. Sessions contain factories and datagrams. Protocols describe semantics and optional sessions. Bindings attach records or protocols to a transport. Bindings may map negotiated tokens to several protocols. Resolve references by stable IDs to avoid cyclic object graphs.

**Declaration rules.** Use frozen, slotted dataclasses with the existing `SerdeMixin`, tuples for ordered collections, explicit discriminators and schema versions. Reserve built-in kinds. Extension IDs use a package namespace and major version. Separate the wire token, logical protocol ID, package version and schema revision. Equality and plan fingerprints include every wire-affecting option. Keep live providers, buffers, mutable defaults, generated message classes and connection handles out of the graph.

**Validation boundaries.** Constructors reject locally invalid values. Composition checks protocol, record and binding compatibility. Linkers check installed providers and target capabilities. Negotiation checks actual offers and peer limits. Runtime checks live sizes, deadlines and transitions. Diagnostics include the spec path, offending field, requested value, allowed alternatives and remediation.

## 4. Serialization

`CodecSpec(kind, schema_version, ...)` describes a value contract. `CodecRegistrySpec` lists permitted declarations. A separate provider resolves a spec to an encoder and/or decoder. `encode(value) -> bytes` and `decode(bytes) -> value` form the pure interface. Text/binary transport representation is an explicit mapping decision. UTF-8 bytes are decoded to ASGI text only at a text adapter.

| Spec | Options and invariants | Initial qualification |
|---|---|---|
| JsonCodecSpec | UTF-8, compact separators, Unicode policy, finite numbers, duplicate-key policy | Nested values, invalid UTF-8, numeric limits and legacy byte fixtures |
| TextCodecSpec | Encoding and error policy, strict UTF-8 for WS text | Split multibyte characters, empty string |
| BytesCodecSpec | Bytes, bytearray and memoryview to immutable bytes | Embedded zeroes, invalid mapping input, copy ownership |
| MessagePackCodecSpec | Distinguish text and binary, map-key policy, explicit extension types | Cross-language maps, bytes, unknown extensions |
| CborCodecSpec | Deterministic encoding option, allowed tags, duplicate keys, depth | Golden vectors, disallowed tags, invalid lengths |
| ProtobufCodecSpec | Descriptor-set ID, content digest, fully qualified message name, unknown-field policy | Schema mismatch, evolution fixtures, missing descriptors |
| FixedLayoutCodecSpec | Ordered FixedLayoutFieldSpec entries, widths, signedness, byte order, explicit padding | Identical bytes across Python, browser and native readers |

Fixed layout v1 supports signed and unsigned 8/16/32/64-bit integers, IEEE binary32/64, fixed byte arrays and explicit reserved bytes. Require unique names, positive array lengths, bounded total width, representable values and explicit endian order. Forbid implicit platform alignment. Derive offsets and width once. A fixed-size framer must agree with that width. Changes to field order, scale or interpretation require a new wire revision.

For Protobuf, ship a validated descriptor bundle or resolve one by digest during linking. Do not fetch schemas during message handling. Avoid arbitrary object constructors and unbounded extension hooks. Cap input bytes, nesting, container counts and decoded allocation. Treat narrower application limits as additional constraints.

## 5. Record framing

`RecordSpec(codec, framing, max_record_bytes, ...)` combines a value representation with a boundary rule. A stream can declare distinct inbound and outbound records. For a homogeneous duplex stream, one record is shorthand for both. Use per-direction state. Framing acts on serialized bytes.

| RecordFramingSpec variant | Rules |
|---|---|
| WholeMessageFramingSpec | Exactly one record per assembled WS message or bounded HTTP entity. Transport fragmentation is invisible here. |
| LengthPrefixedFramingSpec | Unsigned width, endian order, body-only length and zero-length policy. Validate before allocating. WT control uses uint32 big-endian. |
| VarintLengthFramingSpec | Declare the varint dialect, width, maximum prefix size and canonical encoding. QUIC and Protobuf varints are distinct. |
| DelimiterFramingSpec | Nonempty delimiter, escape policy, empty-line and final-line policy. Handle delimiters split across reads. |
| FixedSizeFramingSpec | Positive byte count. Buffer a trailing partial record until more bytes or terminal truncation. |
| StreamFramingSpec | Stream of chunks with a final marker. Expose bytes incrementally to a streaming consumer. Bound any whole-stream aggregation explicitly. |
| DatagramFramingSpec | One record per datagram. Enforce the minimum of peer, carrier and application limits including headers. No implicit fragmentation. |
| MultipartFramingSpec | Boundary from content type or encoder, part metadata, total bytes, part size and count limits. Keep file bodies as bytes. |

A framer creates fresh decoder state per stream and direction. `frame(payload)` emits record bytes or chunks. `feed(chunk)` yields zero or more complete records. `finish()` drains permitted final data or reports truncation. `abort()` discards pending bytes exactly once. Message and datagram adapters provide explicit boundaries. Empty payload, EOF, cancellation and reset are distinct inputs.

Never infer a record boundary from a QUIC read, an ASGI receive call or a sender write. Enforce budgets on partial prefixes, partial bodies, emitted records per scheduler turn and aggregate buffered bytes per session. Bound incomplete-record lifetime. Yield fairly with pending complete records retained. A reset discards only the affected decoder.

**Reference vectors.** JSON `{"id":1}` is eight UTF-8 bytes. Its uint32 record is `00 00 00 08 7b 22 69 64 22 3a 31 7d`. Splitting at every byte position must emit exactly one record. Joining two copies must emit two. A prefix of `00 30 00 01` exceeds the existing 3 MiB control limit and fails before reading the body.

## 6. Transport bindings and paths

Consolidate the current binding module by moving definitions first, then switching lowering to normalized descriptors. Keep one normalization function for object and mapping inputs.

| Destination under bindings/ | Existing members and target role |
|---|---|
| binding_spec.py, registry.py | BindingSpec, BindingRegistrySpec, TransportBindingSpec, existing ProtocolBindingSpec union and event-key types. Preserve the distinction between binding unions and ApplicationProtocolSpec. |
| http_spec.py | HTTPBindingSpec, HttpRestBindingSpec, HttpRestProtocolBindingSpec, HttpJsonRpcBindingSpec, HttpJsonRpcProtocolBindingSpec, HttpStreamBindingSpec, SseBindingSpec and RestRequestJson |
| websocket_spec.py | WsBindingSpec, WebSocketBindingSpec and WebSocketProtocolBindingSpec lower to one WS session descriptor |
| webtransport_spec.py | WebTransportBindingSpec, WebTransportProtocolBindingSpec, WebTransportStreamSpec, WebTransportDatagramSpec, lanes, stream kinds and legacy control-stream coercion |
| message_spec.py, datagram_spec.py | MessageBindingSpec and DatagramBindingSpec remain generic attachment points |
| exchange.py, profiles.py | Preserve existing exchange names, aliases, allowed combinations and profile mappings. Direction, exchange and delivery guarantees remain independent. |
| paths.py | Default path lookup, named RPC endpoint resolution, explicit overrides and mount composition |
| normalization.py, validation.py | Canonical binding kinds, mapping coercion, implied protocol mappings, compatibility checks and ambiguity rejection |
| projection.py | Runtime metadata, event keys, family and subevent derivation, documentation and plan inputs |

### Resolution contract

| Explicit carrier | Omitted local connection path | Protocol examples |
|---|---|---|
| http.jsonrpc, https.jsonrpc | `/rpc` | JSON-RPC 2.0 |
| ws | `/ws` | Raw, JSON-RPC, NDJSON, MQTT |
| wss | `/wss` | Same choices on secure WS |
| webtransport | `/wt` | JSON-RPC control, MOQT, AgentBus, Haptics |

1. Preserve omission through authoring and serialization. Use `None` for inheritance in new declarations. An explicit `/` means root. Reject the empty string in new input. Legacy adapters preserve their historical semantics.
2. Resolve an explicit binding path first. For HTTP JSON-RPC, resolve an explicitly named endpoint through its endpoint registry. Preserve the existing `"default"` endpoint key. It is a lookup key, never the literal URL segment. Reject incompatible explicit path and endpoint selections.
3. Otherwise resolve the nearest router default, application default, then the table above. Compose mount prefixes once using the existing path machinery. For example a router mounted at `/api` with a local WS override `/events` exposes `/api/events`. Reject a path containing an authority, query or fragment. Preserve existing route parameters and slash policy.
4. Determine ws versus wss from the declared binding. TLS termination, proxy headers or the selected JSON-RPC mapping must not silently change a route. Preserve existing REST, SSE, generic message and HTTP-stream path policies.
5. Derive the route table, documentation, client URLs, trace metadata and executable graph from the same resolved descriptor. Remove path-string heuristics for inferring JSON-RPC. An ordinary REST endpoint named `/rpc` remains REST.

**Session sharing.** Group compatible connection candidates by host/mount, carrier and resolved path. Within a group select a negotiated mapping, then dispatch by method, type or stream role. Two JSON-RPC methods can share one endpoint. Reject conflicting session policies, duplicate method names, two tokenless fallbacks or ambiguous raw handlers. A token selects exactly one session plan. Do not merge routes with incompatible authorization or lifecycle policies.

**Table migration.** Existing generated `/ws/{alias}` and `/wt/{alias}` routes retain their paths under the legacy profile. Introduce a versioned shared-session profile. Suffixes for explicit per-operation routes stay explicit. A migration report lists old and new URLs, merged operations and unresolved collisions. Offer opt-in aliases during a transition. Never redirect an established session. Switch the default for new declarations with a documented compatibility release.

## 7. Application protocols and negotiation

| Declaration | Required semantics |
|---|---|
| ApplicationProtocolSpec | Stable name, wire version, accepted records or session, envelope rules, legal transitions, dispatch and capability requirements |
| ProtocolMessageSpec | Unique message kind, direction, schema reference, allowed states, optional reply kinds and terminal behavior |
| EnvelopeSpec | Discriminator, payload location, version field, optional request and metadata fields |
| DispatchSpec | Map validated discriminators to canonical operation IDs. Unknown values follow explicit protocol error rules. |
| CorrelationSpec | Request and reply field rules, uniqueness scope, notification behavior, deadlines, cancellation and late-reply policy |
| SubprotocolSpec | Exact wire token plus protocol reference, allowed carriers, version mapping and optional transport-specific record overrides |
| NegotiationSpec | Required selection flag, server or client preference, ordered candidates on the binding and explicit fallback policy |
| ProtocolSessionSpec | Initial state, permitted transitions, stream factories, datagrams, negotiated limits, idle and shutdown policy |

### Built-in mappings in 013

* **REST** retains existing method, resource, body and response conventions. HTTP content negotiation is independent of WS and WT session selection.
* **JSON-RPC 2.0** owns request, result, error, notification, ID and batch semantics. Decode syntax errors separately from invalid envelopes and unknown methods. Preserve IDs, suppress notification replies and avoid sending an empty response batch. Validate batch members independently. Cap batch size and concurrent work. Any change from legacy whole-batch rejection needs a versioned compatibility test. See the [JSON-RPC specification](https://www.jsonrpc.org/specification).
* **SSE** owns UTF-8 event formatting, event names, IDs, retry fields, multi-line data and blank-line termination. Preserve encode-only support until a decoder is independently qualified.
* **NDJSON** is the JSON plus newline record preset. On WS the existing `ndjson` token remains an inferred compatibility mapping. An NDJSON mapping must specify whether a message contains a bounded record batch or permits carry-over. Preserve the existing adapter's golden behavior.

| JSON-RPC carrier | Boundary and attachment | Negotiation |
|---|---|---|
| HTTP(S) | One HTTP body, including an optional JSON-RPC batch | Named endpoint and HTTP media policy |
| WS(S) | One JSON-RPC object or batch per text message | Required `jsonrpc` by existing Tigrbl convention |
| WT | First bidirectional control stream, uint32 length-prefixed UTF-8 records | Preserve existing tokenless routes. A new explicit mapping may require a versioned private token. |

### Selection algorithm

1. Before acceptance resolve the path group, ordinary admission checks and a bounded list of valid offered tokens. Preserve exact case and client order. Parse WS tokens and WT Structured Field strings with their respective grammars.
2. Limit candidates to installed, linked, transport-compatible and authorized mappings. Compute the exact intersection, using declared server order by default or peer order under client preference. Validate duplicate or conflicting registrations before serving.
3. If a selection is required and the intersection is empty, deliberately deny before acceptance. If selection is optional, allow only an explicit tokenless plan under the declared fallback policy. Default fallback applies to absent offers only. Never recover from malformed input or authorization failure by silently downgrading.
4. Emit one selected token through the transport adapter. The server independently confirms it was offered. Bind the matching immutable plan for the lifetime of the session. No per-message renegotiation.
5. Preserve the distinction between offered, supported, required and selected values in diagnostics. Ordinary TLS ALPN, WT session protocol and in-stream role IDs are separate identifiers.

WS uses [ASGI scope offers and accept selection](https://asgi.readthedocs.io/en/latest/specs/www.html#websocket). WT uses [WebTransport application protocol negotiation](https://datatracker.ietf.org/doc/html/draft-ietf-webtrans-http3-17#section-3.3) and the [browser API](https://www.w3.org/TR/webtransport/). Pin the supported draft and test actual clients. A request header such as `WT-Available-Protocols: "agentbus.v2", "agentbus.v1"` may yield `WT-Protocol: "agentbus.v1"`. Advertise no token for a tokenless connection. Never select the first offer without checking application support.

## 8. Sessions, streams and factories

Use `ProtocolSessionSpec` because the existing [SessionSpec compatibility module](../../pkgs/010_core/tigrbl_core/tigrbl_core/_spec/session_spec.py) already refers to database engine sessions. A protocol session owns application state across operations. Each operation gets its own transaction lifecycle.

### Session contract

`connecting → admitted → accepted → active → draining → closed`. Denial is terminal before acceptance. Handshake-dependent protocols can require an initialization exchange between accepted and active. Invalid transitions stop the affected scope. Draining refuses new work and finishes or cancels pending operations by deadline. Finalizers run once even when disconnect races with task cancellation.

| Spec | Fields and responsibilities |
|---|---|
| ProtocolStreamSpec | Unique role name, direction, inbound/outbound records or shared record, allowed messages, role identification, ordering and completion rules |
| StreamFactorySpec | Stream reference, initiator, creation trigger, instance key, maximum instances, open deadline, queue policy, reuse and terminal triggers |
| ProtocolDatagramSpec | Role, discriminator, record, legal direction, application size ceiling, optional sequence/expiry policy and behavior on loss, duplicates or reordering |
| WebTransportStreamSpec | Existing physical lane constraints such as bidi or uni, purpose and opening order. Lower to a compatible required capability. |
| WebTransportDatagramSpec | Existing datagram lane requirement and inner framing. Lower to a transport attachment plus protocol record. |

**Direction and ownership.** An initiator is client or server. A bidirectional stream has one creator and two sending directions. A unidirectional stream sends from its initiator. Reject impossible reply paths. Model bidirectional request/response and server-only delivery distinctly. A WS endpoint needs an explicit application multiplexing protocol to emulate multiple logical channels.

| Factory trigger | Instance key | End condition |
|---|---|---|
| on_connect | Session + singleton role | Session shutdown or mandated control-stream termination |
| on_demand | Session + role | Idle deadline or explicit release |
| per_request / per_invocation | Request ID or invocation ID | Completion, cancellation or deadline |
| per_subscription / per_topic | Subscription ID or topic key | Unsubscribe, expiry or last consumer |
| per_track | Track and protocol-defined subdivision | End of group, rotation or unpublish |
| per_transfer | Transfer ID | Verified completion, abort or reset |
| pooled | Session + role + slot | Release after clean record boundary, otherwise retire |

### Stream establishment

1. Resolve the compiled factory, authorize the trigger, validate the active session and reserve capacity atomically. Apply the smallest configured, peer and carrier limits. Use bounded queues or explicit refusal. Deduplicate repeated opens by request ID.
2. For a local initiator issue a semantic open effect. For a peer initiator await an incoming stream or send a protocol-defined request to that peer. A request to the peer cannot allocate its physical stream.
3. The transport allocates or accepts the physical stream. Track pending, opened, failed and cancelled results. A first-send-only adapter may satisfy a lazy unidirectional factory. Require explicit-open support for factories that need an ID before any write.
4. Associate the stream with its role by a protocol-defined preamble, a correlated control announcement or a uniquely defined first stream. Specify the byte format and version per mapping. Bound pending associations, reject duplicate IDs and unknown roles, and handle either arrival order. No application dispatch before identification.
5. Allocate independent decoder state and attach the session, logical role, instance ID, physical stream ID and correlation IDs. Allocate invocation identity only for complete dispatchable work. Do not infer the role from a QUIC numeric ID.
6. Handle half-close, FIN, reset and stop-sending independently. Release reservations on failed opens, timeouts and cancellation. If a cancelled allocation completes late, close the orphaned physical stream. Reset discards pending records and releases only that stream's attachments unless the protocol specifies a session-terminal control failure.

Datagrams have no stream factory. A mapping with multiple datagram roles must provide an unambiguous discriminator. Do not treat a datagram as a fragment of an ordered stream. A protocol that depends on freshness or loss tolerance must declare acceptable carrier behavior, including whether reliable ordered fallback is acceptable.

## 9. Worked declarations

The following examples use proposed imports. Normalization expands shortcuts into the same canonical descriptors. The first two WS declarations are equivalent alternatives.

```python
from tigrbl import (
    JsonRpcFramingSpec, JsonRpcProtocolSpec, WsBindingSpec,
    WebTransportBindingSpec,
)

legacy = WsBindingSpec(proto="wss", framing=JsonRpcFramingSpec())
current = WsBindingSpec(proto="wss", protocol=JsonRpcProtocolSpec())
control = WebTransportBindingSpec(path="/control", protocol=JsonRpcProtocolSpec())
```

The WS alternatives each compile to `/wss`, token `jsonrpc`, a text message and JSON-RPC dispatch. The WT binding creates a persistent control stream at `/control`. A new application can also compose heterogeneous records explicitly.

```python
from tigrbl_core._spec import (
    ApplicationProtocolSpec, CborCodecSpec, DatagramFramingSpec,
    FixedLayoutCodecSpec, FixedLayoutFieldSpec, LengthPrefixedFramingSpec,
    NegotiationSpec, ProtocolDatagramSpec, ProtocolSessionSpec,
    ProtocolStreamSpec, RecordSpec, StreamFactorySpec, SubprotocolSpec,
    WebTransportBindingSpec,
)

control_record = RecordSpec(
    codec=CborCodecSpec(),
    framing=LengthPrefixedFramingSpec(width=4, byte_order="big"),
)
sample = RecordSpec(
    codec=FixedLayoutCodecSpec(
        byte_order="big",
        fields=(
            FixedLayoutFieldSpec("sequence", "uint32"),
            FixedLayoutFieldSpec("timestamp_us", "uint64"),
            FixedLayoutFieldSpec("value", "float32"),
        ),
    ),
    framing=DatagramFramingSpec(max_record_bytes=16),
)
control_stream = ProtocolStreamSpec(
    name="control", direction="bidirectional",
    identification="first_bidi", record=control_record,
)
telemetry = ApplicationProtocolSpec(
    name="telemetry", version="1",
    session=ProtocolSessionSpec(
        streams=(StreamFactorySpec(
            stream=control_stream, initiator="client",
            creation="on_connect", max_concurrent=1,
        ),),
        datagrams=(ProtocolDatagramSpec(name="sample", record=sample),),
    ),
)
binding = WebTransportBindingSpec(
    subprotocols=(SubprotocolSpec(token="telemetry.v1", protocol=telemetry),),
    negotiation=NegotiationSpec(required=True, preference="server"),
)
```

This describes the wire contract at `/wt`. The sample occupies 16 bytes. The application must still attach authorized operations to control messages and samples. The compiler reports missing operation bindings before mounting an executable service. A multi-version binding lists another token and complete protocol descriptor in preference order. Each version may define a different record shape.

## 10. Capabilities and compilation

Capability records describe what is **required**, **implemented**, **linked for this target**, **offered by the peer** and **selected at runtime**. Keep these stages visible. A declared spec alone does not confer executable support.

| Descriptor | Fields checked by the compiler or adapter |
|---|---|
| CodecCapabilities | Kind/version, text or opaque bytes, encode/decode directions, schema needs, determinism, range and size constraints, supported targets |
| FramingCapabilities | Message/stream/datagram boundaries, incremental input, streaming output, EOF policy, maximum prefix/body, buffering requirements |
| ProtocolCapabilities | Carriers, legal roles, initialization, negotiation, required effects, message directions, correlation and cancellation semantics |
| BindingCapabilities | HTTP version and stack, secure transport, message kinds, session negotiation, peer/local bidi and uni, lazy or explicit open, resets, datagrams, maximum payload |
| Provider descriptor | Namespaced ID, spec schema range, implementation revision, dependencies, target-specific linker symbol and fixture revision |

**Resolution.** Freeze an app-scoped provider registry after explicit registration. Validate declaration → normalize defaults and aliases → expand presets → validate topology → group routes → link codecs, framers, dispatch tables and effect handlers → emit graph, diagnostics and documentation. Compile shared immutable descriptors once and instantiate state per session. Preserve separate logical operation ID, connection route, token, lane identity and message discriminator. Reject accidental overwrites.

For every required feature intersect the implementation, execution target and carrier capabilities. At handshake narrow the plan to peer support. A provider with only a Python implementation remains usable for Python. Native export must report the unsupported node and dependency chain. No silent Python replay, JSON substitution, change of stream direction or token downgrade. Include provider revisions, schema digests, wire options, route policy and ordered negotiation candidates in plan/cache fingerprints.

| Example diagnostic | Required outcome |
|---|---|
| `binding[/wt].streams[work].codec: provider msgpack missing` | Link failure with dependency hint |
| `binding[/wss].subprotocols[1]: duplicate token chat.v1` | Declaration rejected |
| `session[video].streams[track]: server bidi open unavailable` | Refuse incompatible target before serving |
| `session[sensors].datagrams[sample]: 16 bytes exceeds peer maximum` | Reject required mapping or disable an explicitly optional lane |
| `native → control → codec[custom]: missing lowering` | Preflight blocker tied to the exact graph node |

Publish a machine-readable capability report per target. Distinguish missing evidence, known unsupported combinations and verified passes. Project it to operator documentation and client descriptors. Preserve current transport-stack validity and draft gates in [transport_stack.py](../../pkgs/010_core/tigrbl_core/tigrbl_core/_spec/transport_stack.py).

## 11. Atoms and runtime execution

### Refactor 040_atoms without double encoding

| Existing owner | Move or retain |
|---|---|
| `atoms/framing/codec.py` | Move pure serializers to 011, boundary code to 012 and JSON-RPC validation to 013. Keep FrameCodec, FRAME_CODECS and helper functions as adapters over linked built-ins. |
| `atoms/framing/app_frame.py` | Keep the established `framing.decode` and `framing.encode` atom names, context contract and tracing. Delegate to composed implementations. |
| `atoms/framing/websocket_jsonrpc.py` | Preserve legacy entry points and labels. Share the JSON-RPC envelope implementation. Move ASGI text/bytes wrapping to the WS transport adapter. |
| `atoms/framing/webtransport_records.py` | Extract the incremental uint32 decoder and serializer. Retain import shims and existing maximum. Preserve split, joined and trailing partial record semantics. |
| Transport and system atoms | Keep ASGI receive, accept, send, close and control effect construction here. Make stream open completion explicit where supported. |

Proposed executable atom groups under `tigrbl_atoms/atoms/`:

```text
serialization/   encode, decode
framing/         frame, feed, finish, abort, legacy composite encode/decode
protocol/        negotiate, validate_envelope, correlate, resolve_operation, shape_response
session/         admit, accept, drain, finalize
stream/          request_open, attach, identify, half_close, reset, release
transport/       existing WS, WT, HTTP and datagram event adapters
```

The kernel selects either a legacy composite or its expanded children for execution. Preserve a single logical framing span and stable atom identities. Never run both implementations on one payload. Pure functions receive values, bytes or decoder state. Atoms read and write the invocation context. Transport adapters alone translate between ASGI events and payloads.

```text
Ingress   receive → identify lane → feed boundary → decode value → validate envelope
          → dispatch authorized operation → transaction and hooks
Egress    shape reply → correlate → encode value → frame → emit → apply continuation
Terminal  finish or abort decoder → release correlations → run finalizers → close
```

**045_kernel.** Extend [protocol binding compilation](../../pkgs/045_kernel/tigrbl_kernel/tigrbl_kernel/protocol_bindings.py), [the WS chain](../../pkgs/045_kernel/tigrbl_kernel/tigrbl_kernel/protocol_chains/websocket.py) and WT session plans. Emit declarative codec, record, negotiation, session, stream-factory and datagram plan nodes. Link references before serving. Preserve structural session open/close around existing message phases, hook ordering, operation identity, authorization, commit and error behavior. A control response uses nonterminal continuation. Notification completion does not close the channel.

**050_runtime.** [WS](../../pkgs/050_runtime/tigrbl_runtime/tigrbl_runtime/channel/websocket.py) and [WT](../../pkgs/050_runtime/tigrbl_runtime/tigrbl_runtime/channel/_asgi_webtransport.py) channels host selected plan references, active role maps, decoder instances, outstanding requests, queue credits and cancellation handles. Execute the kernel plan. Do not reclassify protocol tokens or choose codecs from payload content. Backpressure pauses reads or bounds queues by declared policy. Never let one slow stream consume the full session budget.

**060–080.** Preserve [WebTransport semantic operations](../../pkgs/060_ops/tigrbl_ops_webtransport/tigrbl_ops_webtransport/ops.py). Adapt commands to effects. Route all app, router, decorator, path, table-profile and factory declarations through the same normalization and projection. Update [path lowering](../../pkgs/070_concrete/tigrbl_concrete/tigrbl_concrete/_mapping/appspec/path_lowering.py), docs filters and generated clients together.

**Failure scope.** Deny an invalid handshake before accept. Map syntax, invalid request, unknown method, invalid params and invocation failure separately in JSON-RPC. Reset a malformed independent stream according to policy. Drop or report an invalid datagram without manufacturing a reliable reply. Preserve legacy Haptics error acknowledgements in its compatibility mapping. Session-fatal failures drain owned resources. Record bounded reason codes, sizes and counts, never complete payloads or arbitrary peer-supplied metric labels.

## 12. Shared contract and server changes

| Repository | Deliverable |
|---|---|
| tigr-asgi-contract | Extend source schemas, event classification, binding/framing projections and capability declarations. Regenerate Python, Rust and TypeScript models and fixtures together. |
| Tigrcorn | Parse and validate offers, enforce selected values, advertise real transport capabilities, implement or explicitly decline stream effects. |
| Tigrbl | Declare policy, select compatible plans, validate stream roles and execute application semantics. |

**Contract.** Preserve standard WS `scope["subprotocols"]` and `websocket.accept.subprotocol`. Document the lifetime of selected metadata separately from the initial scope. Add ordered WT offers and optional accept selection through a versioned extension. Keep binding, application protocol, codec, boundary, stream direction and transport identity distinguishable. Legacy framing classifiers retain their declared allowed values. Introduce new metadata with a versioned projection rather than putting arbitrary codec IDs in old closed enums.

The present WT event taxonomy includes send, receive, close, reset, stop-sending and datagrams. Propose a capability-gated extension with application effect `webtransport.stream.open`, inbound `webtransport.stream.opened` and `webtransport.stream.open_failed`. Define request ID, session ID, direction, initiator, resulting stream ID or bounded error code. Require at most one terminal result per request, cancellation and disconnect semantics, and a documented rule for late completion. Keep role and operation names internal unless a wire protocol requires them. These are proposed Tigr events, not standard ASGI events.

**Server.** Audit `tigrcorn-protocols/.../webtransport/wire.py` and HTTP/3 handler integration. Replace simple split/join helpers with Structured Fields parsing and string serialization for the pinned WT draft. Test quoted offers, malformed syntax, no match, exact membership and multiple request fields. Exercise the full CONNECT path through acceptance. Verify WS offer handling across HTTP/1.1, HTTP/2 and HTTP/3, including repeated request headers and illicit manual response headers.

The inspected `http3/handler/webtransport_send.py` lazily maps a logical server-to-client ID to a physical unidirectional stream. Its bidi branch uses an existing ID. Keep these capabilities distinct from explicit server-created bidi streams. Add the latter only when allocator, flow control, reset, ownership, peer limits and interop tests are complete. No application-side ID allocation.

**Version skew.** New framework plus old server can use existing effects only when the requested plan fits them. Old framework plus new server retains legacy events unless it opted into extensions. Test both directions and missing capabilities. Confirm WT browser API availability independently of server support.

## 13. The 091 extension suite

Use the distribution pattern of `090_engines` with protocol-specific registration. Each package owns declarations, provider metadata, any specialized codec/framer, protocol state transitions, optional atoms, operation adapters, documentation, examples, positive and negative fixtures and an interoperability report. Keep the core import graph independent of these wheels.

| Distribution | Public spec | Initial mapping | First conformance milestone |
|---|---|---|---|
| tigrbl-subprotocol-agentbus | AgentBusProtocolSpec | WT, legacy route and proposed `agentbus.v1` | Existing browser invocation and independent work streams |
| tigrbl-subprotocol-haptics | HapticsProtocolSpec | WT, legacy JSON and proposed `haptics.v1` | Equivalent pulse and acknowledgement across two peers |
| tigrbl-subprotocol-moqt | MoqtProtocolSpec | WT, pinned draft token | Independent publish/subscribe and object delivery |
| tigrbl-subprotocol-graphql-transport-ws | GraphQLTransportWsProtocolSpec | WS(S), `graphql-transport-ws` | Independent client subscription and completion |
| tigrbl-subprotocol-mqtt | MqttProtocolSpec | WS(S), `mqtt` | Independent MQTT 5 client handshake and bounded QoS 0 exchange |

These five are the named initial packages. Additional media or application protocols require their own named wire contract and evidence. AgentBus and Haptics tokens are local proposals. Do not advertise a version until the corresponding peers implement the mapping.

### Common package contract

```text
pkgs/091_subprotocols/tigrbl_subprotocol_<name>/
  pyproject.toml  README.md
  tigrbl_subprotocol_<name>/
    __init__.py  registration.py  _spec/
    negotiation.py  session.py  messages.py  operations.py
    streams.py  datagrams.py  framing.py       # only where applicable
  tests/unit/  tests/conformance/  tests/interop/
  fixtures/  examples/
```

Use an explicit app-level provider list, optionally resolved through a versioned entry-point group such as `tigrbl.subprotocols.v1`. Discovery lists metadata. Only configured packages activate. A descriptor declares package and protocol versions, supported carriers, exact tokens, spec types, operation and effect requirements, lowerings and target support. Reject collisions within the same route group, unresolved dependencies and incompatible schema majors. Multiple versions can coexist when their wire tokens and plan identities are distinct. Freeze the registry before compiling an app.

### AgentBus

Extract reusable [message semantics from the sibling repository](../../../wt-agentbus/pkgs/wt_agentbus_tigrbl/src/wt_agentbus_tigrbl/protocol.py). Keep Swarmauri adapters, concrete agents, tools and UI in the application. Preserve `hello/ready`, attach/detach, invoke/delta/final, tool call/result, cancellation, checkpoint, error, heartbeat and artifact/upload messages. Preserve session, stream, trace and reply identifiers. Define a versioned mapping document before introducing new stream preambles.

Use a singleton control role and one client bidi work role per invocation. Upload and artifact delivery may use opposite unidirectional roles when available. Require association metadata before raw chunks. Specify maximum transfer size, end marker and cancellation behavior. Preserve the legacy browser exchange as a fixture. A MessagePack work stream requires an explicit compatible version or negotiated capability. Test two concurrent invocations, reversed completions, cancellation of one, nested tool replies and continued use of the other.

### Haptics

Keep [legacy JSON behavior](../../../haptic_demo/backend/haptic_demo/protocol.py) at `/wt`, including sequence echo, error shapes, the 1,200-byte application ceiling, default pattern and 12-entry acknowledgement cap. Keep vibration, gamepad and visual fallback in [the browser](../../../haptic_demo/frontend/src/haptics.ts). Test the control stream separately from pulse datagrams.

For the proposed binary profile, document sequence, time units, actuator ID, intensity scale, duration limits and endianness. A possible single pulse is uint32 sequence + uint64 timestamp in microseconds + uint16 duration in milliseconds + uint8 intensity + uint8 actuator, 16 bytes total. A single pulse cannot express an arbitrary legacy pattern. Retain the JSON pattern command until a separately versioned pattern representation exists. Define freshness and duplicate suppression, acknowledgement correlation and local device limits. Verify Python and browser vectors before live device testing.

### MOQT

Pin [MOQT draft 23](https://datatracker.ietf.org/doc/html/draft-ietf-moq-transport-23) for the first experimental mapping and use its matching `moqt-23` identifier. Re-evaluate the peer's supported revision before release. Keep setup, requests, track namespaces, subscriptions, groups, subgroups, fetches, object headers, ordering and datagram behavior in the extension. Follow the pinned stream types and integer encodings. Do not wrap MOQT objects in the generic Tigrbl length prefix. Model unsupported features explicitly. Test independent peer setup, subscription, object delivery, cancellation, version mismatch and flow-control exhaustion. Publish a feature matrix before claiming conformance.

### GraphQL over WebSocket

Follow the [graphql-transport-ws protocol](https://github.com/enisdenjo/graphql-ws/blob/master/PROTOCOL.md). Use WS text JSON, initialization deadline, connection acknowledgement, ping/pong, subscribe, next, error and complete. Multiplex by operation ID. Keep initialization authorization independent of operation authorization. Attach a GraphQL executor through a provider. Test duplicate IDs, invalid ordering, disconnect cleanup, client completion during emission and simultaneous subscriptions. Keep older `graphql-ws` wire semantics separate.

### MQTT over WebSocket

Pin [MQTT 5.0, section 6](https://docs.oasis-open.org/mqtt/mqtt/v5.0/os/mqtt-v5.0-os.html#_Toc3901288) and use binary WS data with the `mqtt` token. Parse MQTT fixed headers and Remaining Length incrementally across WS messages, allowing multiple packets in one message. Negotiate the MQTT protocol level inside CONNECT. Support CONNECT/CONNACK, PINGREQ/PINGRESP, DISCONNECT and a documented QoS 0 publish/subscribe subset first. Explicitly gate retention, persistence, QoS 1/2, authentication modes and broker features. Test fragmented packets, invalid lengths, keep-alive expiry, packet limits and client disconnect. A subset must be labeled as such.

### Extension release rule

Each wheel must install and uninstall independently of the main suite. Publish exact dependency ranges, wire revisions, target support, round-trip vectors, interoperability versions and documented exclusions. Test the main suite with no extensions, one extension and all five enabled. An unavailable optional provider must affect only plans that require it.

## 14. Compatibility and public imports

### Import migration

| Surface | Target |
|---|---|
| `tigrbl_core._spec.serialization` | CodecSpec, seven built-in codec declarations, FixedLayoutFieldSpec, CodecRegistrySpec and CodecCapabilities |
| `tigrbl_core._spec.framing` | RecordSpec, RecordFramingSpec, eight boundary variants, FramingRegistrySpec, FramingCapabilities and legacy presets |
| `tigrbl_core._spec.bindings` | TransportBindingSpec, existing binding classes and aliases, paths, exchange, profiles and validation |
| `tigrbl_core._spec.protocols` | ApplicationProtocolSpec, SubprotocolSpec, NegotiationSpec, ProtocolSessionSpec, message, envelope, correlation, dispatch, stream, factory, datagram and built-in protocol specs |
| `tigrbl_core._spec` | Lazy exports of the same class objects and existing public helpers |
| `tigrbl_core._spec.binding_spec` | Compatibility re-exports for old imports and persisted class paths |
| `tigrbl` | Public authoring specs and existing aliases through 080_facade. No import-time optional dependencies. |
| `tigrbl_subprotocol_<name>` | Concrete extension-specific declarations and provider registration |

Update lazy export maps, `__all__`, type-checking imports, stubs, facade tests, guide snippets and API reference in the same change. Ensure old and new imports return identical class objects. Preserve old constructor positional order and keyword names through adapters. Use keyword-only fields for new optional settings. Avoid naming collisions with field, message, datagram and engine specs by qualifying protocol-specific types.

```python
from tigrbl_core._spec.serialization import JsonCodecSpec
from tigrbl_core._spec.framing import RecordSpec
from tigrbl_core._spec.bindings import WsBindingSpec
from tigrbl_core._spec.protocols import StreamFactorySpec
from tigrbl import WebTransportBindingSpec
from tigrbl_subprotocol_agentbus import AgentBusProtocolSpec

agents = WebTransportBindingSpec(path="/agents", protocol=AgentBusProtocolSpec())
```

### Legacy codec and preset ledger

| Existing keys | Preserve during decomposition |
|---|---|
| `json`, `websocket.json` | JSON value codec plus body/message adapter. Retain WS text output. |
| `jsonrpc`, `websocket.jsonrpc` | JSON-RPC preset with envelope preparation, validation and carrier mapping. Preserve insertion of version on encode where currently supported. |
| `ndjson`, `websocket.ndjson` | JSON + newline preset with explicit final newline and batch policies, retain WS token inference. |
| `text`, `websocket.text` | UTF-8 bytes for standalone encoder and ASGI text for WS output. |
| `bytes`, `binary`, `websocket.bytes`, `websocket.binary` | Shared raw bytes implementation. Preserve distinct legacy keys, metadata, validation and ASGI bytes output. |
| `stream` | Byte passthrough with caller-controlled lifetime. No newly introduced prefix. |
| `sse` | Event formatting and UTF-8 encode only. Unsupported decode still fails. |
| `multipart/form-data` | Preserve current part structure, filenames, headers, content type and boundary checks. |

Keep `get_frame_codec`, `supported_frame_codecs`, `encode_frame`, `decode_frame` and WT inner-frame helpers. Snapshot their return types, exceptions, ordering and observable bytes. Separate corrected behavior from compatibility changes. Legacy `JsonFramingSpec`, `JsonRpcFramingSpec`, `NdjsonFramingSpec`, `TextFramingSpec`, `BytesFramingSpec`, `BinaryFramingSpec`, `StreamFramingSpec`, `SseFramingSpec` and `MultipartFormDataFramingSpec` expand through one preset resolver.

**Conflict rule.** Explicit canonical settings and a legacy shortcut may coexist only if their normalized meanings agree. Reject conflicts with a field-level diagnostic. Preserve WT's prohibition on top-level application framing. Translate `inner_framing` on its declared lane. Preserve first-bidi control requirements, purpose, opening order, subscription acknowledgement versions and explicit exchanges. Legacy token tuples do not create multiple distinct protocol implementations. Require concrete mappings before selecting different behaviors. Preserve historical lowercasing for legacy input where required by fixtures. New wire tokens retain exact case.

**Persistence.** [Current serde](../../pkgs/010_core/tigrbl_core/tigrbl_core/_spec/serde.py) records Python module and qualified class names. Maintain the legacy reader and aliases for trusted historic graphs. Introduce versioned portable descriptors with stable type IDs, tagged bytes, ordered collections and explicit schema migrations. Resolve portable IDs through an allowlisted registry. Reject unknown required types, unsupported majors, callable references and lossy repr fallbacks. Preserve an inspectable unresolved extension descriptor for tooling. Require resolution before linking. Read both formats before writing the new one by default. Keep old artifacts for rollback. New envelopes must never be blindly loaded by older readers.

## 15. Delivery and rollback

Each wave produces a separately reviewable change with evidence. Promote settled decisions to ADRs and requirement-level specs with feature, test and evidence links. Reconcile adjacent changes to runtime routes, executable graphs and table profiles before editing shared files.

| Wave | Deliverable and owning packages | Exit evidence | Rollback boundary |
|---|---|---|---|
| 0 | Inventory current API, registry, generated routes, serialization fixtures, wire bytes and shipped clients | Baseline snapshots of all 15 keys, representative old AppSpecs and assembled routes | Documentation and fixtures only |
| 1 | Split 010 modules and add aliases without semantic changes | Import identity, old graph reads, identical metadata and routes | Restore original module implementations, keep new aliases readable |
| 2 | Add 011–013 implementations, descriptors, provider discovery and build entries | Isolated wheel installs and codec/framer golden vectors | Keep existing atoms on legacy implementations |
| 3 | Replace 040 internals and link 045 plans for HTTP, WS and existing WT control | Differential traces and exact bytes, no duplicate execution | Select previous plan revision at application startup |
| 4 | Centralize paths, profiles, public imports, facade, docs, clients and named RPC handling | Route diff reviewed, omitted/explicit cases and conflicts verified | Pin legacy routing profile and previous client manifest |
| 5 | Version tigr-asgi-contract, then qualify Tigrcorn, then enable Tigrbl negotiation and stream effects | Generated model parity, handshake and physical stream tests across version pairs | Disable unsupported capability advertisements, retain legacy paths |
| 6 | Migrate AgentBus and Haptics behind explicit versioned mappings | Browser-to-server interoperability plus retained legacy demo tests | Route new sessions to old mapping and drain existing sessions |
| 7 | Add pinned MOQT, GraphQL transport WS and MQTT packages independently | Per-package peer tests, documented subsets and rejected cases | Remove affected registration after draining sessions |
| 8 | Qualify native targets, publish migrations and decide compatibility sunset | Link reports, rebuilt clients, release matrix and rollback rehearsal | Retain prior wheels, graph readers and known-good descriptors |

Before any default switch, produce a dry-run migration report listing app/route, old and new path, protocol token, effective record format, required extras, unsupported targets, affected clients and suggested explicit overrides. A change to default paths, persisted identity or accepted wire formats needs release notes and an explicit compatibility policy. Keep live sessions pinned to their linked revision. Do not replay side effects to compare old and new plans. Compare pure transforms and captured fixtures offline.

## 16. Qualification and acceptance

Put regression logic in package test suites. CI should install the selected environment and run standard project test commands. Mark peer, browser, native and device suites separately. Record missing dependencies or unavailable environments as blocked evidence.

| Owner | Required tests and pass condition |
|---|---|
| 010 | Every spec round-trips through supported readers. Invalid combinations fail with stable locations. No optional import on core startup. |
| 011 | Test all seven codecs, malformed UTF-8, unsupported extension tags, numeric and size bounds, descriptor mismatch, fixed-layout offsets and independent vectors. |
| 012 | Split each fixture at every byte offset, join multiple records, randomize chunking, test malformed prefixes, overflow, exact limits, EOF, reset and interleaved decoders. No partial dispatch. |
| 013 | Exercise JSON-RPC requests, results, errors, notifications, empty and mixed batches, unknown methods and ID preservation. Check REST metadata and SSE output. |
| 040 | Compare all legacy adapter results and failure modes. Spy on transformation counts. Validate one decode and one encode per applicable record and no ASGI envelope leakage into pure codecs. |
| 045 / 050 | Verify operation lifecycle, state isolation, stream correlation, independent cancellation, queue saturation, late open, reset during send, disconnect and exactly-once cleanup. |
| 060–080 | Confirm equivalent plans across AppSpec, decorator, table, router and direct factory. Validate all import paths, public docs, generated routes and client URLs. |
| Shared contract | Regenerate all language models, test event direction, version gates, missing IDs, invalid discriminators and both old/new integration pairs. |
| Tigrcorn | Test WS HTTP/1.1, H2 and H3 where enabled. Exercise WT CONNECT, exact offers, no selection, server uni allocation, explicit-open acknowledgement, peer limits and unsupported server bidi. |
| 091 | Run each extension alone, together and absent. Verify independent peers, correct token selection, role identification, cleanup and incompatible version refusal. |
| Native and clients | Check deterministic graph export, explicit blockers and parity on supported targets. Compare Python, browser and native payloads against shared fixture bytes. |

### Mandatory routing and negotiation cases

| Input | Expected result |
|---|---|
| Omitted path for HTTP/HTTPS JSON-RPC, WS, WSS, WT | `/rpc`, `/rpc`, `/ws`, `/wss`, `/wt` respectively |
| Explicit `/`, `/rpc` on WS or `/custom` on any carrier | Exact local path retained, router mount composed once |
| Named HTTP RPC endpoint, configured prefix and explicit conflicting path | Resolve registered default or reject conflict without mounting an unintended endpoint |
| WS JSON-RPC offers [other, jsonrpc] | Select jsonrpc and dispatch only its linked plan |
| Required jsonrpc with no offers, wrong case or unrelated offer | Reject before acceptance |
| Two versions with opposite server/client preferences | Deterministic selection according to declared policy |
| Legacy raw WS with no offers | Accept only declared tokenless plan |
| WT with illegal top-level framing or ambiguous stream role | Reject during composition |
| Two operations sharing a method name in one selected plan | Reject collision with both source locations |
| WT partial control prefix then two records | No invocation for partial data, then two independent dispatches, stream remains open |
| Cancel during local open or disconnect with active streams | No orphaned handles, reservations, decoder buffers or pending correlations |

### Evidence and release decisions

Start from [binding tests](../../pkgs/010_core/tigrbl_core/tests/test_binding_spec.py), [serde tests](../../pkgs/010_core/tigrbl_core/tests/test_spec_serde.py), [codec tests](../../pkgs/210_tests/tigrbl_tests/tests/unit/runtime/test_runtime_frame_codec_contract.py), [WS framing tests](../../pkgs/210_tests/tigrbl_tests/tests/unit/runtime/test_websocket_framing_runtime_contract.py), [WT plan tests](../../pkgs/045_kernel/tigrbl_kernel/tests/test_webtransport_session_plan.py) and the [transport demo matrix](../../pkgs/170_examples/transport_surface_matrix_demo/README.md). Correct stale NDJSON negative examples by offering a conflicting token or testing a missing client offer. Omitted declaration metadata already permits inference.

Capture before/after bytes per record, throughput, latency percentiles, peak buffered bytes and per-session memory for fixed payloads, fragmented records and concurrent sessions. Record hardware, target, dependency versions and sample counts. Set regression budgets from the baseline before promoting new defaults. Test shutdown with no residual stream state. Keep interoperability results tied to peer and draft versions.

**Acceptance requires** preservation of old imports and declared compatibility behavior, verified new path defaults, successful pure and composed codec tests, explicit failure for unsupported capabilities, demonstrated session isolation, and separate release evidence for each advertised extension. A protocol may ship experimentally with clearly bounded features. Core release readiness and full protocol conformance are separate decisions.

**Decisions to record before implementation** are the final package tier allocations, compatibility window for legacy paths and serialized graphs, supported WT draft and extension event names, initial private tokens and wire revisions, and the peer matrix for each 091 distribution. The defaults above are the proposed starting point.
