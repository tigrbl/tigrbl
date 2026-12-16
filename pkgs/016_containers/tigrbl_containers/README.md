# tigrbl-containers

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-containers</strong></p>
<p align="center">Container providers for structured byte streams.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-containers/"><img alt="pypi: tigrbl-containers unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-containers%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/pyproject.toml"><img alt="Source version: 0.4.0" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.0&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/pyproject.toml"><img alt="Layer: 016_containers" src="https://img.shields.io/static/v1?label=Layer&amp;message=016_containers&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-containers/"><img alt="pypi downloads: tigrbl-containers: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-containers%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/README.md"><img alt="README hits: tigrbl-containers" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/016_containers/tigrbl_containers/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Container transforms accept complete byte parts. Instantiate one per direction.

### Why This Package

Stream producers and consumers need to agree on entry boundaries and when a reader can resume.

### When to Use

Use ZIP to collect numbered entries and WebM to relay parts that a publisher has already separated.

### Features

ZIP readers enforce byte and entry limits. WebM checkpoint detection combines the cluster prefix with the publisher’s keyframe flag.

### Non-Goals

The application owns transport selection and resource limits.

---

## Getting Started

### Prerequisites

Use Python 3.11 through 3.15 and a checkout of the Tigrbl repository.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
`tigrbl-containers` is not declared published. From the source checkout:

```bash
uv pip install .
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
`tigrbl-containers` is not declared published. From the source checkout:

```bash
python -m pip install .
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
`tigrbl-containers` is not declared published. From a separate Poetry project, replace the path with your checkout:

```bash
poetry add /path/to/tigrbl-containers
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/docs/readme/quick_start.py).

```python
from tigrbl_containers import ZipEntries

writer = ZipEntries(4096, encode=True)
writer.feed(b"one")
writer.feed(b"two")
(archive,) = writer.finish()
reader = ZipEntries(4096, encode=False)
reader.feed(archive)
assert reader.finish() == (b"one", b"two")
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The example prints `tigrbl_containers`.

---

## Usage

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/docs/readme/usage.py).

```python
from tigrbl_containers import WEBM_CLUSTER, webm_checkpoint

assert webm_checkpoint(WEBM_CLUSTER, keyframe=True)
assert not webm_checkpoint(WEBM_CLUSTER, keyframe=False)
```
<!-- readme-standards:end example.usage -->

### Configuration

See the [stream pipeline guide](../../../docs/developer/STREAM_PIPELINES.md) for configuration and lifecycle details.

### Error Handling

Validate the selected binding and provider settings before accepting input. Report rejected records through the application error policy.

### Best Practices

ZIP uses bounded, numbered, uncompressed entries and produces output at finish.
WebM relays publisher-delimited parts beginning with an EBML initialization.
The publisher identifies independently decodable blocks. The relay checks for
a cluster boundary before treating a marked part as a checkpoint. It does
not transcode, mux or parse arbitrary recorder fragments.

---

## Package Boundary

### What It Owns

Layer `016_containers` covers byte boundaries and incremental record decoding.

### Public API and Import Surfaces

Import `ZipEntries`, `WebMParts`, `webm_checkpoint` from `tigrbl_containers`.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

Use the dependencies declared in [pyproject.toml](pyproject.toml).

### Protocol Consumers

Developers composing Tigrbl protocol bindings.

### Extensions

Keep custom integrations outside `tigrbl_containers` and test them against its public imports.

---

## Operations and Readiness

### Operational Requirements

From the repository root run `uv sync --package tigrbl-containers`.

### Health and Observability

Track invocation counts and errors at the calling operation. Avoid logging raw payloads.

### Security and Resource Limits

Limit input sizes and concurrent work at the binding. Validate untrusted input before using decoded values.

### Compatibility

Check the Python version and dependency constraints in [pyproject.toml](pyproject.toml) before upgrading.

---

## Verification

### Tests

Run `uv run --package tigrbl-containers --with pytest python -m pytest docs/readme` from the package directory.

### Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

### Evidence

The [example tests](./docs/readme/test_examples.py) execute both examples. Integration tests cover selected combinations in the [conformance suite](../../../pkgs/210_tests/tigrbl_tests/tests/conformance).

---

## FAQ

### Why

**Why import this package directly?** A direct dependency makes sense when your code imports `tigrbl_containers` independently of the application facade.

### How

**How do I check the import?** Run `uv run --package tigrbl-containers python docs/readme/quick_start.py` from this directory.

### When

**When should I retest?** Run the examples and the consuming application's tests whenever you upgrade the package or change its binding.

---

## Documentation and Related Packages

### More Documentation

[Documentation](../../../docs/README.md) | [Catalog](../../../docs/developer/PACKAGE_CATALOG.md) | [Layout](../../../docs/developer/PACKAGE_LAYOUT.md)

### Related Packages

See `tigrbl_atoms` for integration with compiled stream pipelines.

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-containers](https://pypi.org/project/tigrbl-containers/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Include a focused test with any change to the public API.

### Development Setup

This is the package-local distribution entry point for `pkgs/016_containers/tigrbl_containers`.

From the repository root run `uv sync --package tigrbl-containers`.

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
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/016_containers/tigrbl_containers/NOTICE) for attribution.
<!-- readme-standards:end notices -->
