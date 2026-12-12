# WebSockets and Server-Sent Events

## WebSockets

Migrate an app or router WebSocket decorator to an explicit `OpSpec` with a
`WsBindingSpec`. Wrap the callback in `WebSocketSession` to keep control of
accept, receive, send, and close. Supply the operation through `ops` on
`App`, `TigrblApp`, `Router`, or `TigrblRouter`. Declarative configurations
can use `AppSpec.ops` or `RouterSpec.ops`.

```python
from tigrbl import OpSpec, TigrblApp, WebSocketSession, WsBindingSpec
from tigrbl_core._spec import TextFramingSpec


async def echo(socket):
    await socket.accept()
    await socket.send_text(await socket.receive_text())
    await socket.close()


binding = WsBindingSpec(
    proto="ws",
    path="/ws/echo",
    framing=TextFramingSpec(),
    exchange="bidirectional_stream",
)
operation = OpSpec(
    alias="echo",
    target="custom",
    bindings=(binding,),
    exchange=binding.exchange,
    handler=WebSocketSession(echo),
    persist="skip",
    expose_routes=False,
    expose_rpc=False,
    expose_method=False,
)
app = TigrblApp(ops=(operation,))
```

Use `websocket_ctx` or a WebSocket table profile to bind a table operation.
The core binding spec owns the path, framing, exchange, and subprotocols.
Concrete app composition lowers the declared operation, and the runtime
dispatches the session through the compiled plan.

For a router-scoped operation, pass the same spec to
`TigrblRouter(ops=(operation,))` and mount it with `app.include_router(router)`.
Write the binding path relative to the router mount. A binding at `/ws/echo`
mounted under `/tenant` serves `/tenant/ws/echo`.

## WHATWG SSE

The framework now exposes a first-class SSE surface:

- `EventStreamResponse(...)`
- event dictionaries are encoded to `text/event-stream`
- SSE body framing is covered by the operator-surface tests

## Notes

This closure is at the framework/operator surface boundary. Runtime now owns
the websocket execution path, while transport/server protocol concerns still
remain delegated to the serving layer.
