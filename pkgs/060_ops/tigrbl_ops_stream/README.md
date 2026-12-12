# tigrbl-ops-stream

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-ops-stream?

Session-local stream operations. Physical stream I/O belongs to the carrier.

## Why use this package?

Use `operation("write_stream", hooks=...)` to declare an internal operation.
The public facade exposes the same declaration via `ops.stream("write_stream")`.
For direct calls, construct `StreamOperations(scope["state"]["tigrbl.factories"])`
once per negotiated session. Calls share session state across operation handlers.

| Purpose | Operations |
|---|---|
| Request a carrier stream | open_bidi_stream, open_unidi_stream |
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

## When should I install it?

Install it when your application directly imports `tigrbl_ops_stream`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/060_ops/tigrbl_ops_stream`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-ops-stream`.

## Surface Coverage

`Reader`, `StreamReader`, `open_bidi_stream`, `open_unidi_stream`, `close_stream`, `StreamOperations`

## What It Owns

Layer `060_ops` covers the following area. Reusable application operations for session and stream management.

## Public API and Import Surface

Import from `tigrbl_ops_stream`.

## Usage Examples

```python
from tigrbl_ops_stream import Reader
```

## How To Choose This Package

Choose this distribution for direct use of ops stream. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_core`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
