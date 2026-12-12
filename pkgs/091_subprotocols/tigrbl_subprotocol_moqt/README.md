# tigrbl-subprotocol-moqt

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-subprotocol-moqt?

This package provides the subprotocol moqt implementation for Tigrbl.

## Why use this package?

Experimental declaration for `moqt-23`. Call `registration()` to obtain the explicit mapping. This wheel does not install a server, register a route, or advertise peer conformance.

The control module implements [draft 23](https://datatracker.ietf.org/doc/html/draft-ietf-moq-transport-23) vi64 integers, incremental control boundaries and first-SETUP ordering. Message bodies remain opaque. Session linking fails until the draft-specific stream parsers and lifecycle handlers exist.

## When should I install it?

Install it when your application directly imports `tigrbl_subprotocol_moqt`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/091_subprotocols/tigrbl_subprotocol_moqt`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-subprotocol-moqt`.

## Surface Coverage

`MoqtProtocolSpec`, `registration`

## What It Owns

Layer `091_subprotocols` covers the following area. Optional application subprotocol declarations and implementations.

## Public API and Import Surface

Import from `tigrbl_subprotocol_moqt`.

## Usage Examples

```python
from tigrbl_subprotocol_moqt import MoqtProtocolSpec
```

## How To Choose This Package

Choose this distribution for direct use of subprotocol moqt. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_ops_stream`, `tigrbl_core`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
