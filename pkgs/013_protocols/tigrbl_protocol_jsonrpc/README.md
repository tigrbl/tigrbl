# tigrbl-protocol-jsonrpc

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-protocol-jsonrpc?

Carrier-independent JSON-RPC response semantics.

## Why use this package?

Choose the application envelope before binding a transport.

## When should I install it?

Install it when your application directly imports `tigrbl_protocol_jsonrpc`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/013_protocols/tigrbl_protocol_jsonrpc`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-protocol-jsonrpc`.

## Surface Coverage

`error_response`, `result_response`

## What It Owns

Layer `013_protocols` covers the following area. Application protocol linking and JSON-RPC envelopes.

## Public API and Import Surface

Import from `tigrbl_protocol_jsonrpc`.

## Usage Examples

```python
from tigrbl_protocol_jsonrpc import error_response
```

## How To Choose This Package

Choose this distribution for direct use of protocol jsonrpc. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_codec_jsonrpc`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
