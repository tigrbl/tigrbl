# tigrbl-framing-jsonrpc

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-framing-jsonrpc</strong></p>
<p align="center">Prepare and validate JSON-RPC envelopes independently of serialization and record boundaries.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-framing-jsonrpc/"><img alt="pypi: tigrbl-framing-jsonrpc unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-framing-jsonrpc%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/pyproject.toml"><img alt="Source version: 0.4.2" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.2&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/pyproject.toml"><img alt="Layer: 013_application_framing" src="https://img.shields.io/static/v1?label=Layer&amp;message=013_application_framing&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-framing-jsonrpc/"><img alt="pypi downloads: tigrbl-framing-jsonrpc: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-framing-jsonrpc%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/README.md"><img alt="README hits: tigrbl-framing-jsonrpc" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/013_application_framing/tigrbl_framing_jsonrpc/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Prepare and validate JSON-RPC envelopes independently of serialization and record boundaries.

### Why This Package

Reuse one envelope provider across whole messages and incrementally framed records.

### When to Use

Install it when your application directly imports `tigrbl_framing_jsonrpc`.

### Features

`link`

### Non-Goals

The application owns transport selection and resource limits.

---

## Getting Started

### Prerequisites

Use Python 3.11 through 3.15 and a checkout of the Tigrbl repository.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
`tigrbl-framing-jsonrpc` is not declared published. From the source checkout:

```bash
uv pip install .
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
`tigrbl-framing-jsonrpc` is not declared published. From the source checkout:

```bash
python -m pip install .
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
`tigrbl-framing-jsonrpc` is not declared published. From a separate Poetry project, replace the path with your checkout:

```bash
poetry add /path/to/tigrbl-framing-jsonrpc
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/docs/readme/quick_start.py).

```python
import tigrbl_framing_jsonrpc

print(tigrbl_framing_jsonrpc.__name__)
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The example prints `tigrbl_framing_jsonrpc`.

---

## Usage

Use `result_response(result, request_id)` and `error_response(code, message, request_id, data=...)` to build replies. Use `error_envelope(error, request_id)` to preserve an existing error object, including explicit null data. The caller decides whether a reply is due.

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/docs/readme/usage.py).

```python
from tigrbl_framing_jsonrpc import link


def build_provider(spec):
    return link(spec)
```
<!-- readme-standards:end example.usage -->

### Configuration

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

### Error Handling

Validate the selected binding and provider settings before accepting input. Report rejected records through the application error policy.

### Best Practices

Choose this distribution for JSON-RPC envelope handling. Check the declared dependencies when assembling a deployment.

---

## Package Boundary

### What It Owns

Layer `013_application_framing` covers application envelopes and containers.

### Public API and Import Surfaces

Import from `tigrbl_framing_jsonrpc`.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

Use the dependencies declared in [pyproject.toml](pyproject.toml).

### Protocol Consumers

Developers composing Tigrbl protocol bindings.

### Extensions

Keep custom integrations outside `tigrbl_framing_jsonrpc` and test them against its public imports.

---

## Operations and Readiness

### Operational Requirements

From the repository root run `uv sync --package tigrbl-framing-jsonrpc`.

### Health and Observability

Track invocation counts and errors at the calling operation. Avoid logging raw payloads.

### Security and Resource Limits

Limit input sizes and concurrent work at the binding. Validate untrusted input before using decoded values.

### Compatibility

Check the Python version and dependency constraints in [pyproject.toml](pyproject.toml) before upgrading.

---

## Verification

### Tests

Run `uv run --package tigrbl-framing-jsonrpc --with pytest python -m pytest docs/readme` from the package directory.

### Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

### Evidence

The [example tests](./docs/readme/test_examples.py) check source syntax. Integration tests cover selected combinations in the [conformance suite](../../../pkgs/210_tests/tigrbl_tests/tests/conformance).

---

## FAQ

### Why

**Why import this package directly?** A direct dependency makes sense when your code imports `tigrbl_framing_jsonrpc` independently of the application facade.

### How

**How do I check the import?** Run `uv run --package tigrbl-framing-jsonrpc python docs/readme/quick_start.py` from this directory.

### When

**When should I retest?** Run the examples and the consuming application's tests whenever you upgrade the package or change its binding.

---

## Documentation and Related Packages

### More Documentation

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

### Related Packages

`tigrbl_core`

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-framing-jsonrpc](https://pypi.org/project/tigrbl-framing-jsonrpc/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Include a focused test with any change to the public API.

### Development Setup

This is the package-local distribution entry point for `pkgs/013_application_framing/tigrbl_framing_jsonrpc`.

From the repository root run `uv sync --package tigrbl-framing-jsonrpc`.

### Notes for Maintainers

Update the maintained examples when public imports change.

---

## Governance

### Ownership and Decision Making

Propose public interface changes through a Tigrbl pull request.

### Standards and Policies

Follow the [package README policy](../../../tools/readme/POLICY.md).

### Lifecycle and Migration

This package is active in the workspace. Use the [composition guide](../../../docs/developer/composable-protocols.md) when changing bindings.

---

## License and Attribution

### License

<!-- readme-standards:begin license -->
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/013_application_framing/tigrbl_framing_jsonrpc/NOTICE) for attribution.
<!-- readme-standards:end notices -->
