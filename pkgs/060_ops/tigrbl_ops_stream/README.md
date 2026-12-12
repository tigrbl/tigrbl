# tigrbl-ops-stream

Use `operation("write_stream", hooks=...)` to declare an internal operation.
The public facade exposes the same declaration via `ops.stream("write_stream")`.
For direct calls, construct `StreamOperations(scope["state"]["tigrbl.factories"])`
once per negotiated session. Calls share session state across operation handlers.

| Purpose | Operations |
|---|---|
| Request a carrier stream | open_stream, open_bidi_stream, open_unidi_stream |
| Manage a declared role | create_stream, accept_stream, reject_stream, bind_stream |
| Terminate work | close_stream, reset_stream, cancel_stream |
| Transfer records | read_stream, write_stream, finish_stream, stop_sending |
| Control application delivery | pause_stream, resume_stream, grant_credit |

The module-level async open functions and `close_stream` build portable command
dictionaries. Use the WebTransport adapter to select a lane and produce the
carrier command. The session methods manage local state. Physical sends,
resets and late allocation cleanup remain the responsibility of the binding.

On the server, a client-initiated unidirectional stream can only be read.
A server-initiated one can only be written. FIN closes one direction.
The reader and application state are released once both directions are done.
A reset or cancellation releases both immediately.

A standalone `StreamReader` can retire a protocol-specific incremental reader
on FIN or failure, as used by the MOQT control parser.
