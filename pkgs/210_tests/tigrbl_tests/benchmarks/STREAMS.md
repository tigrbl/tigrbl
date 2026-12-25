# Stream ownership and record boundaries

A WebTransport receive event can contain part of a record, one record, or several records. Choose a record framer and a codec independently of the operation lifetime. A bare text or byte stream with no declared record boundaries keeps its existing whole-stream behavior. The established JSON-RPC binding keeps its method dispatcher.

## Bidirectional echo

```python
from tigrbl import (
    LengthPrefixedFramingSpec,
    OperationLifetime,
    OpSpec,
    RecordSpec,
    TextCodecSpec,
    TigrblApp,
    WebTransportBindingSpec,
)


async def echo(ctx):
    async for value in ctx.stream:
        await ctx.stream.send(value)


binding = WebTransportBindingSpec(
    path="/wt",
    profile="bidi_stream",
    lifetime=OperationLifetime.STREAM,
    record=RecordSpec(TextCodecSpec(), LengthPrefixedFramingSpec()),
    queue_capacity=16,
)
app = TigrblApp(ops=(OpSpec(
    alias="echo", target="custom", handler=echo, persist="skip",
    expose_routes=False, expose_rpc=False, expose_method=False,
    exchange="bidirectional_stream", bindings=(binding,),
),))
```

The peer writes a four-byte big-endian length followed by UTF-8 bytes for each record. It can read the response before sending the next length. FIN ends the receive direction. Returning from the handler finishes the writable direction. Use `await ctx.stream.finish()` for an earlier send FIN. A client unidirectional stream is receive-only.

| Lifetime | Handler input | Invocation and operation hook frequency |
|---|---|---|
| `session` | Iterate `ctx.session` for incoming streams, then iterate each stream for decoded records | Once per connection |
| `stream` | Iterate `ctx.stream` | Once per peer stream |
| `record` | Read `ctx.record` and return a value for a bidirectional response | Once per complete record |

Session handlers own consumption of their streams. Finish each stream after draining it. A sequential session handler can block other streams while awaiting input. Choose stream lifetime for independently scheduled handlers. Long-lived operations require `persist="skip"`. Invoke a separate transactional operation for work that needs database ownership. Hooks and dependencies disqualify a handler from direct execution.

These bindings handle client-initiated `bidi_stream` and `unidi_client_stream` lanes. Use a dedicated path for a session owner. A path can otherwise have one framed binding per lane with distinct stream roles. Protocol negotiation, legacy RPC routes and raw framed ownership cannot share that path. The stream role is selected by lane. To set a concurrency limit, supply a compatible client `StreamFactorySpec` with a `ProtocolStreamSpec` containing the record. The shorthand above allows 16 concurrent streams. The kernel exposes the same factories through `scope["state"]["tigrbl.factories"]` for stream operations.

The queue capacity counts pending decoded records per stream. A full queue yields once to its consumer. Persistent overflow, malformed input and factory limit violations fail the session and release its resources. A peer stream reset cancels only that stream's task. Disconnect cancels outstanding work. The application must await its sends and handle cancellation.

## Bound stream I/O

Use `from tigrbl import BoundStream` for handlers that work across transports.

```python
from tigrbl import BoundStream


async def echo_values(stream: BoundStream):
    async for value in stream:
        await stream.send(value)
    await stream.finish()
```

A WebSocket session callback can call `await ws.accept()` followed by
`await echo_values(ws.stream)`. WebSocket values preserve text and binary types.
WebTransport exposes the same interface through `ctx.stream` and the streams
yielded by `ctx.session`. HTTP response iterators use a send-only adapter internally.

Check `stream.capabilities` before using an optional operation. A stream has
one reader. `await stream.receive()` raises `StopAsyncIteration` at EOF. A
cancelled read leaves an already delivered value available for the next read.
On WebTransport, `cancel()` discards buffered records and releases the local
consumer. A peer reset still terminates the lane. These adapters do not
advertise outbound `reset`. Calling it raises `NotImplementedError`.
`finish()` sends FIN on a writable WebTransport stream, closes a WebSocket,
or ends the HTTP body.

Transport hooks bind at session entry and run on matching events, including
FIN. Operation hooks keep the lifetime in the table above. Owned WebTransport
bindings omit the per-event trace by default. Enable it before session entry
with `scope["state"].setdefault("tigrbl_webtransport", {})["trace_events"] = True`.
An active trace sink, atom tracing, or a preallocated trace list also enables it.
Legacy WebTransport bindings retain tracing. Hook execution and hook history
are independent of event tracing.

## WebSocket record bindings

Use `WsBindingSpec(lifetime="stream")` with the same `echo(ctx)` handler above.
This defaults to one UTF-8 text record per WebSocket message. A plain operation
with `lifetime="session"` receives `ctx.session.stream` and the negotiated
`ctx.session.subprotocol`. Existing `WebSocketSession(endpoint)` callbacks
continue to own their handshake and raw WebSocket methods. Use a plain
operation for a declared `record`. Long-lived operations require `persist="skip"`.

```python
from tigrbl import WsBindingSpec, RecordSpec, LengthPrefixedFramingSpec, TextCodecSpec


async def echo_record(ctx):
    return ctx.record


binding = WsBindingSpec(
    path="/ws",
    lifetime="record",
    record=RecordSpec(TextCodecSpec(), LengthPrefixedFramingSpec()),
)
```

Each complete record invokes the operation and its hooks once. A record
declaration alone selects record ownership. A single WebSocket message can
carry many length-prefixed records or part of one. The default
`WholeMessageFramingSpec` uses the native message boundary, checks the byte
limit, and skips incremental buffering. Whole UTF-8 text records on the text
carrier produce text replies. Other combinations produce binary messages.
JSON-RPC keeps its existing dispatcher. A mapped subprotocol can declare a
different record codec and frame for each negotiated token.

For event sizes and types, set `scope["state"]["tigrbl_websocket_trace_events"]`
before ingress and inspect `scope["state"]["tigrbl_websocket_trace"]`. This trace
is lighter than the WebTransport event history. Session and stream ownership
share a single invocation identity. Record ownership creates an identity per
operation. The legacy socket callback can generate identity data per message.

### Logical streams

A session operation can call
`await ctx.session.run_streams(handler, unpack=unpack, pack=pack, max_streams=16, capacity=16)`.
The application extension supplies synchronous functions. `unpack(record)`
returns a logical ID (integer or nonempty string), a value and a Boolean
end flag. `None` means no data. `pack(id, value, final)` constructs an outgoing
record. Each handler consumes one `BoundStream` through peer completion.
Writes share a serialized carrier. Disconnect cancels active handlers.
Overflow fails the session. These tasks share the session operation and
hooks. No multiplexing protocol is implicitly negotiated.

## Exclusive WebTransport receive ownership

Set `exclusive_receive=True` on a stream- or session-owned
`WebTransportBindingSpec` when the application guarantees one incoming
stream at a time. The shorthand factory then has `max_concurrent=1`. An
explicit factory must declare that limit. The owner reads the carrier while
awaiting the next record or stream. It observes peer resets and disconnects
on those reads. A handler doing unrelated work must arrange its own timeout.
Overlapping streams fail the session. A session handler must finish the
current stream before awaiting another. Keep the default concurrent reader
when independent progress or immediate peer cancellation is needed.

## Operation specialization

Eligible raw record operations reuse the ordered PRE_HANDLER and POST_HANDLER
wrappers. Operations with extra dependencies or an input schema retain the
compiled input and validation atoms. Security, transaction ownership, output
schemas, unknown hooks, generator dependencies and unsupported phases retain
general execution. The kernel keeps error edges and the executor keeps
resource acquisition and release. Traced operations use the instrumented path.

## Persistent JSON-RPC

`JsonRpcFramingSpec().record()` selects JSON with whole-message boundaries.
Pass `LengthPrefixedFramingSpec()` for a byte stream. The record carries
the serialized JSON value. JSON-RPC dispatch owns method selection, response
envelopes, error handling and notification policy. WebSocket and WebTransport
share a session-local operation link where supported. Only stable stream
metadata is reused. Each RPC has a fresh identity and operation context.

## Measuring the paths

Run the following files from the benchmark directory in a workspace environment.

- `python tigrbl_socket_records.py --items 160 --blocks 24 --binary` checks native WebSocket lifetimes, tracing, record hooks, fresh connections, illustrative JSON logical streams, and matching WS/WT record providers. Inputs for the matched pairs are encoded before timing. The logical-stream benchmark includes JSON envelope processing and a separate finish record.
- `python tigrbl_owned_streams.py --items 160 --blocks 24` checks each reply before delivering the next record on a persistent stream. The separate-stream case uses one FIN per request. Each row includes session, record, reply and operation counters.
- `python tigrbl_stream_ladder.py --items 160 --blocks 24` measures the legacy unframed workloads. Fragmented text is buffered to FIN.
- `python tigrbl_stream_controls.py` checks a direct HTTP GET. Use `--binary` for JSON, MessagePack, CBOR, Protobuf and fixed-layout record measurements with their providers installed.
- `python tigrbl_execution_ladder.py --carrier wt_persistent` measures JSON-RPC method dispatch. Repeat with `--hooks`.
- `python tigrbl_live_stream.py` requires a matching Tigrcorn checkout in `TIGRCORN_SOURCE_ROOT` and its transport dependencies. Install websockets 16 for the WSS client. This measures fresh loopback WSS and QUIC connections, including setup and teardown, with identical length-prefixed text. The WebTransport cases compare exclusive and concurrent receive ownership. Other scripts use in-process ASGI.

Use normal Python assertion settings so every measured block validates delivery.

See [incremental byte operations](../../../../docs/byte-transfers.md) for raw uploads and downloads.
