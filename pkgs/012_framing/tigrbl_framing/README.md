# tigrbl-framing

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-framing?

Public linker and compatibility exports for record framing.

## Why use this package?

Allocate a reader for each stream direction when decoding incremental records.

## When should I install it?

Install it when your application directly imports `tigrbl_framing`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/012_framing/tigrbl_framing`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-framing`.

## Surface Coverage

`ByteFramer`, `FramingCapabilities`, `FramingPlan`, `StructuredFraming`, `MultipartLimitError`, `decode_multipart`

## What It Owns

Layer `012_framing` covers the following area. Record boundaries and incremental decoding.

## Public API and Import Surface

Import from `tigrbl_framing`.

## Usage Examples

```python
from tigrbl_framing import ByteFramer
```

## How To Choose This Package

Choose this distribution for direct use of framing. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_core`, `tigrbl_framing_app_frame`, `tigrbl_framing_base`, `tigrbl_framing_datagram`, `tigrbl_framing_delimiter`, `tigrbl_framing_fixed_size`, `tigrbl_framing_length_prefixed`, `tigrbl_framing_multipart`, `tigrbl_framing_ndjson`, `tigrbl_framing_sse`, `tigrbl_framing_stream`, `tigrbl_framing_varint_length`, `tigrbl_framing_whole_message`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
