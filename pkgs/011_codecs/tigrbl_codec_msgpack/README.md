# tigrbl-codec-msgpack

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-codec-msgpack?

This package provides the codec msgpack implementation for Tigrbl.

## Why use this package?

Choose the value representation separately from the record boundaries.

## When should I install it?

Install it when your application directly imports `tigrbl_codec_msgpack`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/011_codecs/tigrbl_codec_msgpack`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-codec-msgpack`.

## Surface Coverage

`reject_ext`, `link`

## What It Owns

Layer `011_codecs` covers the following area. Serialization codec contracts, linking and providers.

## Public API and Import Surface

Import from `tigrbl_codec_msgpack`.

## Usage Examples

```python
from tigrbl_codec_msgpack import link


def build_provider(spec):
    return link(spec)
```

## How To Choose This Package

Choose this distribution for direct use of codec msgpack. Check the declared dependencies when assembling a deployment.

## Related Packages

See the [protocol guide](../../../docs/developer/composable-protocols.md).

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
