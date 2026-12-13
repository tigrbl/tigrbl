# tigrbl-codec-jsonrpc

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-codec-jsonrpc</strong></p>
<p align="center">Validate and serialize JSON-RPC envelopes.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-codec-jsonrpc/"><img alt="pypi: tigrbl-codec-jsonrpc unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-codec-jsonrpc%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/pyproject.toml"><img alt="Source version: 0.4.0.dev1" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.0.dev1&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/pyproject.toml"><img alt="Layer: 990_deprecated_unpublished" src="https://img.shields.io/static/v1?label=Layer&amp;message=990_deprecated_unpublished&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/README.md#lifecycle-and-migration"><img alt="Lifecycle: deprecated" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=deprecated&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-codec-jsonrpc/"><img alt="pypi downloads: tigrbl-codec-jsonrpc: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-codec-jsonrpc%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/README.md"><img alt="README hits: tigrbl-codec-jsonrpc" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/990_deprecated_unpublished/tigrbl_codec_jsonrpc/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<!-- readme-standards:end branding -->

## Migration

This compatibility package was retired before publication. Its source is retained
for reference in layer 990. It is excluded from the active workspace and release
plans.

Use `tigrbl_codec_json` for serialization and `tigrbl_framing_jsonrpc` for
JSON-RPC envelopes. To compose both for an application record, use the framing
facade.

```python
from tigrbl_core._spec import JsonRpcFramingSpec
from tigrbl_framing import link_record

message = link_record(JsonRpcFramingSpec().record())
request = message.encode({"method": "ping", "id": 1})
```

See [composable protocols](../../../docs/developer/composable-protocols.md) for
stream framing and transport bindings.

This archived package-local distribution entry point is excluded from publication.
See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)
