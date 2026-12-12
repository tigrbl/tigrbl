# tigrbl-ops-control

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-ops-control?

Application control messages. No network I/O or automatic delivery guarantees.

## Why use this package?

Use `operation("ping", hooks=...)` for an internal Tigrbl operation or
`dispatch(dispatch_spec(), {"type": "ping", "id": 0})` for a direct reply.
ACK requires a caller-supplied status. NACK requires a code and correlation ID.
Validate ownership of IDs against session state before accepting any outcome.
Only a ping calls for a reply. The caller decides which records to send.
No handler writes transport frames or maintains timers.

Use `await close_session({"session_id": "s", "code": 0})` to prepare a
session close command or `operation("close_session")` for a bound handler.
This trusted action is excluded from incoming message dispatch. The WebTransport
adapter adds its carrier fields and retains the original import path.

## When should I install it?

Install it when your application directly imports `tigrbl_ops_control`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/060_ops/tigrbl_ops_control`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-ops-control`.

## Surface Coverage

`ack`, `nack`, `pong`, `ping`, `error`, `dispatch_spec`

## What It Owns

Layer `060_ops` covers the following area. Reusable application operations for session and stream management.

## Public API and Import Surface

Import from `tigrbl_ops_control`.

## Usage Examples

```python
from tigrbl_ops_control import ack
```

## How To Choose This Package

Choose this distribution for direct use of ops control. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_core`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
