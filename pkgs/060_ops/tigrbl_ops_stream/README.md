# tigrbl-ops-stream

Construct `StreamOperations(scope["state"]["tigrbl.factories"])` for one
negotiated session. Reserve a role before opening a physical stream, then attach
the confirmed stream ID. Cancel failed requests and expire outstanding requests
using the same monotonic clock. Release readers on reset. A final feed releases
the reader automatically. The application owns physical close and reset calls.

Use `operation("reserve", hooks=...)` for an internal operation declaration.
Only pass validated application arguments. The standalone `StreamReader` adapter
can retire a protocol-specific incremental reader on FIN or failure.
