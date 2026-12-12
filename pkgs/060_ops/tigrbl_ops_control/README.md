# tigrbl-ops-control

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-ops-control</strong></p>
<p align="center">Provide reusable application control operations.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-ops-control/"><img alt="pypi: tigrbl-ops-control unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-ops-control%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/pyproject.toml"><img alt="Source version: 0.4.0.dev1" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.0.dev1&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/pyproject.toml"><img alt="Python: &gt;=3.10,&lt;3.15" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.10%2C%3C3.15&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/pyproject.toml"><img alt="Layer: 060_ops" src="https://img.shields.io/static/v1?label=Layer&amp;message=060_ops&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-ops-control/"><img alt="pypi downloads: tigrbl-ops-control: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-ops-control%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/README.md"><img alt="README hits: tigrbl-ops-control" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/060_ops/tigrbl_ops_control/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Application control messages. No network I/O or automatic delivery guarantees.

### Why This Package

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

### When to Use

Install it when your application directly imports `tigrbl_ops_control`.

### Features

`ack`, `nack`, `pong`, `ping`, `error`, `dispatch_spec`

### Non-Goals

The application owns transport selection and resource limits.

---

## Getting Started

### Prerequisites

Use Python 3.10 through 3.14 and a checkout of the Tigrbl repository.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
`tigrbl-ops-control` is not declared published. From the source checkout:

```bash
uv pip install .
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
`tigrbl-ops-control` is not declared published. From the source checkout:

```bash
python -m pip install .
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
`tigrbl-ops-control` is not declared published. From a separate Poetry project, replace the path with your checkout:

```bash
poetry add /path/to/tigrbl-ops-control
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/docs/readme/quick_start.py).

```python
import tigrbl_ops_control

print(tigrbl_ops_control.__name__)
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The example prints `tigrbl_ops_control`.

---

## Usage

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/docs/readme/usage.py).

```python
from tigrbl_ops_control import ack

print(ack.__name__)
```
<!-- readme-standards:end example.usage -->

### Configuration

See the [composition guide](../../../docs/developer/composable-protocols.md) for the binding and provider contracts.

### Error Handling

Validate the selected binding and provider settings before accepting input. Report rejected records through the application error policy.

### Best Practices

Choose this distribution for direct use of ops control. Check the declared dependencies when assembling a deployment.

---

## Package Boundary

### What It Owns

Layer `060_ops` covers the following area. Reusable application operations for session and stream management.

### Public API and Import Surfaces

Import from `tigrbl_ops_control`.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

Use the dependencies declared in [pyproject.toml](pyproject.toml).

### Protocol Consumers

Developers composing Tigrbl protocol bindings.

### Extensions

Keep custom integrations outside `tigrbl_ops_control` and test them against its public imports.

---

## Operations and Readiness

### Operational Requirements

From the repository root run `uv sync --package tigrbl-ops-control`.

### Health and Observability

Track invocation counts and errors at the calling operation. Avoid logging raw payloads.

### Security and Resource Limits

Limit input sizes and concurrent work at the binding. Validate untrusted input before using decoded values.

### Compatibility

Check the Python version and dependency constraints in [pyproject.toml](pyproject.toml) before upgrading.

---

## Verification

### Tests

Run `uv run --package tigrbl-ops-control --with pytest python -m pytest docs/readme` from the package directory.

### Certification Status

See the [current target](../../../docs/conformance/CURRENT_TARGET.md) and [registry](../../../.ssot/registry.json) for qualification scope.

### Evidence

The [example tests](./docs/readme/test_examples.py) check source syntax. Integration tests cover selected combinations in the [conformance suite](../../../pkgs/210_tests/tigrbl_tests/tests/conformance).

---

## FAQ

### Why

**Why import this package directly?** A direct dependency makes sense when your code imports `tigrbl_ops_control` independently of the application facade.

### How

**How do I check the import?** Run `uv run --package tigrbl-ops-control python docs/readme/quick_start.py` from this directory.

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
- [pypi: tigrbl-ops-control](https://pypi.org/project/tigrbl-ops-control/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Include a focused test with any change to the public API.

### Development Setup

This is the package-local distribution entry point for `pkgs/060_ops/tigrbl_ops_control`.

From the repository root run `uv sync --package tigrbl-ops-control`.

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
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_control/NOTICE) for attribution.
<!-- readme-standards:end notices -->
