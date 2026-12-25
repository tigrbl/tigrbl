# tigrbl-framing-header

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-framing-header</strong></p>
<p align="center">Incremental record boundaries determined by a fixed header.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-framing-header/"><img alt="pypi: tigrbl-framing-header unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-framing-header%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/pyproject.toml"><img alt="Source version: 0.4.0" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.0&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/pyproject.toml"><img alt="Layer: 012_record_framing" src="https://img.shields.io/static/v1?label=Layer&amp;message=012_record_framing&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-framing-header/"><img alt="pypi downloads: tigrbl-framing-header: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-framing-header%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/README.md"><img alt="README hits: tigrbl-framing-header" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/012_record_framing/tigrbl_framing_header/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Use a fixed header to determine the total length of a variable-size envelope.
The reader keeps the header in the resulting bytes. The application owns the
header fields, version checks and meaning of the payload.

### Why This Package

A fixed header lets a receiver separate variable-length records even when a transport splits the header across reads.

### When to Use

Each frame retains the original header. Check the header length, version and payload size in the application callback.

### Features

The reader accumulates split headers and returns each complete envelope. The writer rejects records whose encoded size disagrees with the header.

### Non-Goals

The application owns transport selection and resource limits.

---

## Getting Started

### Prerequisites

Use Python 3.11 through 3.15 and a checkout of the Tigrbl repository.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
`tigrbl-framing-header` is not declared published. From the source checkout:

```bash
uv pip install .
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
`tigrbl-framing-header` is not declared published. From the source checkout:

```bash
python -m pip install .
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
`tigrbl-framing-header` is not declared published. From a separate Poetry project, replace the path with your checkout:

```bash
poetry add /path/to/tigrbl-framing-header
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/docs/readme/quick_start.py).

```python
from tigrbl_framing_header import HeaderFramingSpec, link


def size(header):
    return 1 + header[0]


reader = link(HeaderFramingSpec(1, size, 64)).new_framer()
assert reader.feed(b"\x02a") == []
assert reader.feed(b"b\x01c") == [b"\x02ab", b"\x01c"]
assert reader.finish() == []
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The example prints `tigrbl_framing_header`.

---

## Usage

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/docs/readme/usage.py).

```python
from tigrbl_framing_header import HeaderFramingSpec, link


def total_size(header):
    return 1 + header[0]


writer = link(HeaderFramingSpec(1, total_size, 64)).new_framer()
assert writer.frame(b"\x02ok") == b"\x02ok"
```
<!-- readme-standards:end example.usage -->

### Configuration

See the [stream pipeline guide](../../../docs/developer/STREAM_PIPELINES.md) for configuration and lifecycle details.

### Error Handling

Validate the selected binding and provider settings before accepting input. Report rejected records through the application error policy.

### Best Practices

For record composition register the provider module with a local
`FramingRegistry.register_record_framing(HeaderFramingSpec, provider)`.
The callback must be trusted application code.

---

## Package Boundary

### What It Owns

Layer `012_record_framing` covers byte boundaries and incremental record decoding.

### Public API and Import Surfaces

Import `HeaderFramingSpec`, `HeaderFramer`, `link` from `tigrbl_framing_header`.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

Use the dependencies declared in [pyproject.toml](pyproject.toml).

### Protocol Consumers

Developers composing Tigrbl protocol bindings.

### Extensions

Keep custom integrations outside `tigrbl_framing_header` and test them against its public imports.

---

## Operations and Readiness

### Operational Requirements

From the repository root run `uv sync --package tigrbl-framing-header`.

### Health and Observability

Track invocation counts and errors at the calling operation. Avoid logging raw payloads.

### Security and Resource Limits

Limit input sizes and concurrent work at the binding. Validate untrusted input before using decoded values.

### Compatibility

Check the Python version and dependency constraints in [pyproject.toml](pyproject.toml) before upgrading.

---

## Verification

### Tests

Run `uv run --package tigrbl-framing-header --with pytest python -m pytest docs/readme` from the package directory.

### Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

### Evidence

The [example tests](./docs/readme/test_examples.py) execute both examples. Integration tests cover selected combinations in the [conformance suite](../../../pkgs/210_tests/tigrbl_tests/tests/conformance).

---

## FAQ

### Why

**Why import this package directly?** A direct dependency makes sense when your code imports `tigrbl_framing_header` independently of the application facade.

### How

**How do I check the import?** Run `uv run --package tigrbl-framing-header python docs/readme/quick_start.py` from this directory.

### When

**When should I retest?** Run the examples and the consuming application's tests whenever you upgrade the package or change its binding.

---

## Documentation and Related Packages

### More Documentation

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

### Related Packages

`tigrbl_core`, `tigrbl_framing_base`

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-framing-header](https://pypi.org/project/tigrbl-framing-header/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Include a focused test with any change to the public API.

### Development Setup

This is the package-local distribution entry point for `pkgs/012_record_framing/tigrbl_framing_header`.

From the repository root run `uv sync --package tigrbl-framing-header`.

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
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/012_record_framing/tigrbl_framing_header/NOTICE) for attribution.
<!-- readme-standards:end notices -->
