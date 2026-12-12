# tigrbl-framing-ndjson

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python 3.10 | 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.10--3.14-blue)

## What is tigrbl-framing-ndjson?

Legacy line-delimited JSON sequences, including WebSocket payloads.

## Why use this package?

Allocate a reader for each stream direction when decoding incremental records.

## When should I install it?

Install it when your application directly imports `tigrbl_framing_ndjson`.

## Who is it for?

Developers composing Tigrbl protocol bindings.

## Where does it live?

This is the package-local distribution entry point for `pkgs/012_framing/tigrbl_framing_ndjson`.

## How does it fit into Tigrbl?

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

## Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

## Install

From the repository root run `uv sync --package tigrbl-framing-ndjson`.

## Surface Coverage

`decode_ndjson`, `encode_ndjson`, `link`

## What It Owns

Layer `012_framing` covers the following area. Record boundaries and incremental decoding.

## Public API and Import Surface

Import from `tigrbl_framing_ndjson`.

## Usage Examples

```python
from tigrbl_framing_ndjson import link


def build_provider(spec):
    return link(spec)
```

## How To Choose This Package

Choose this distribution for direct use of framing ndjson. Check the declared dependencies when assembling a deployment.

## Related Packages

`tigrbl_codec_json`, `tigrbl_codec_text`, `tigrbl_core`, `tigrbl_framing_base`

## Documentation Links

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

## Support

[Community](https://discord.gg/K4YTAPapjR)

## License

[Apache 2.0](LICENSE) and [NOTICE](NOTICE).
