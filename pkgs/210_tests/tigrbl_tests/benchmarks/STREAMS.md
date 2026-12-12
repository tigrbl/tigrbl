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

## Measuring the paths

Run the following files from the benchmark directory in a workspace environment.

- `python tigrbl_owned_streams.py --items 160 --blocks 24` checks each reply before delivering the next record on a persistent stream. The separate-stream case uses one FIN per request. Each row includes session, record, reply and operation counters.
- `python tigrbl_stream_ladder.py --items 160 --blocks 24` measures the legacy unframed workloads. Fragmented text is buffered to FIN.
- `python tigrbl_stream_controls.py` checks a direct HTTP GET. Use `--binary` for JSON, MessagePack, CBOR, Protobuf and fixed-layout record measurements with their providers installed.
- `python tigrbl_execution_ladder.py --carrier wt_persistent` measures JSON-RPC method dispatch. Repeat with `--hooks`.
- `python tigrbl_live_stream.py` requires a matching Tigrcorn checkout in `TIGRCORN_SOURCE_ROOT` and its transport dependencies. This measures loopback QUIC connections including setup and teardown. Other scripts use in-process ASGI.

Use normal Python assertion settings so every measured block validates delivery.
