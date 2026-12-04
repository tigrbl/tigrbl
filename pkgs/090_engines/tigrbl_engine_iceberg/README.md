# tigrbl-engine-iceberg

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-engine-iceberg</strong></p>
<p align="center">PyIceberg provider for Tigrbl LTAP snapshot reads</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-engine-iceberg/"><img alt="pypi: tigrbl-engine-iceberg unpublished" src="https://img.shields.io/static/v1?label=pypi&amp;message=tigrbl-engine-iceberg%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/pyproject.toml"><img alt="Source version: 0.4.6.dev0" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.6.dev0&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/pyproject.toml"><img alt="Python: &gt;=3.10,&lt;3.15" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.10%2C%3C3.15&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/pyproject.toml"><img alt="Layer: 090_engines" src="https://img.shields.io/static/v1?label=Layer&amp;message=090_engines&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-engine-iceberg/"><img alt="pypi downloads: tigrbl-engine-iceberg: unpublished" src="https://img.shields.io/static/v1?label=pypi%20downloads&amp;message=tigrbl-engine-iceberg%3A%20unpublished&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/README.md"><img alt="README hits: tigrbl-engine-iceberg" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/090_engines/tigrbl_engine_iceberg/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/docs/readme/test_examples.py"><img alt="Tests: pytest suite" src="https://img.shields.io/static/v1?label=Tests&amp;message=pytest%20suite&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Supply a PyIceberg catalog with read access and an explicit table binding.
Bind every authorized row or projection field to its Iceberg field ID and
require a unique, immutable integer or string row key. The provider checks
field identity against the pinned schema and applies scope equalities before
pagination. Commit and retention tooling belongs to the catalog operator.

The optional engine plugin also accepts an `EngineSpec` mapping with
`kind="iceberg"`, a PyIceberg `catalog` configuration, and a `tables`
mapping. Each table entry supplies `identifier`, `row_key`, `field_ids`,
and optionally `max_scan_rows`. Use `RegisteredTableProvider(engine, table)`
to bind that table in the LTAP service. Capability discovery and resource
construction leave the catalog unopened.

### Why This Package

Expose Iceberg catalog versions to Tigrbl without pulling Iceberg into the operation pack.

### When to Use

Use this provider when the physical table is managed by an Apache Iceberg catalog.

### Features

Read snapshot metadata, reopen a pinned history view, and scan authorized rows at a selected snapshot.

### Non-Goals

Writes, tagging, snapshot expiration, compaction, and statistics are outside this package's current scope.

---

## Getting Started

### Prerequisites

Use Python 3.10 through 3.14 and synchronize dependencies from the workspace root.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
`tigrbl-engine-iceberg` is not declared published. From the source checkout:

```bash
uv pip install .
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
`tigrbl-engine-iceberg` is not declared published. From the source checkout:

```bash
python -m pip install .
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
`tigrbl-engine-iceberg` is not declared published. From a separate Poetry project, replace the path with your checkout:

```bash
poetry add /path/to/tigrbl-engine-iceberg
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/docs/readme/quick_start.py).

```python
from tigrbl_engine_iceberg import IcebergReadProvider


def open_catalog():
    raise AssertionError("Operation discovery does not open the catalog")


provider = IcebergReadProvider(
    open_catalog, "sales.orders", row_key="id", field_ids={"id": 1}
)
assert any(
    binding.capability.capability_id == "ltap.get_snapshot"
    for binding in provider.operation_bindings()
)
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The provider advertises snapshot lookup during binding without opening a catalog.

---

## Usage

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/docs/readme/usage.py).

```python
from tigrbl_engine_iceberg import IcebergReadProvider
from tigrbl_ops_ltap import LtapService


def orders_service(catalog, resolve_scope):
    provider = IcebergReadProvider(
        catalog,
        "sales.orders",
        row_key="id",
        field_ids={"id": 1, "tenant": 2},
    )
    return LtapService({"orders": provider}, resolve_scope)
```
<!-- readme-standards:end example.usage -->

### Configuration

Supply a catalog and an explicit table identifier, row key, projected field IDs, and optional scan budget.

### Error Handling

Expired snapshots, missing files, and incompatible schema bindings fail the request rather than selecting a different snapshot.

### Best Practices

Use read-scoped catalog credentials and a stable, unique, non-null integer or string key.

---

## Package Boundary

### What It Owns

The provider owns Iceberg identity, catalog access, pinned scans, and translation of results to portable LTAP types.

### Public API and Import Surfaces

Import `IcebergReadProvider` from `tigrbl_engine_iceberg`.

### Entry Points

<!-- readme-standards:begin entry-points -->
- `tigrbl.engine_plugins` → `iceberg` → `tigrbl_engine_iceberg.plugin:register`
<!-- readme-standards:end entry-points -->

### Injected Dependencies

The application or `EngineSpec` registration supplies a configured PyIceberg catalog.

### Protocol Consumers

`tigrbl-ops-ltap` consumes the provider through versioned bindings.

### Extensions

The registered `iceberg` engine exposes table-specific operation bindings through `EngineSpec`.

---

## Operations and Readiness

### Operational Requirements

The provider needs read access to both the catalog and retained metadata and data files.

### Health and Observability

Measure catalog errors and scan latency in the host application.

### Security and Resource Limits

The provider checks current and pinned field identities and applies scope predicates before bounded page selection.

### Compatibility

The manifest declares the PyIceberg version range used by this adapter.

---

## Verification

### Tests

Run [example tests](./docs/readme/test_examples.py) and [real-catalog integration tests](tests/test_ltap.py).

### Certification Status

The package is a development preview. The SSOT registry records the local integration evidence.

### Evidence

See the [read-only slice](../../../docs/proposals/ltap-read-only-slice.md) and its real-catalog acceptance tests.

---

## FAQ

### Why

Iceberg supplies immutable metadata revisions and snapshots for pinned pagination.

### How

Bind `IcebergReadProvider` directly or select a configured table with `RegisteredTableProvider`.

### When

Choose this adapter when the target catalog already manages Iceberg tables.

---

## Documentation and Related Packages

### More Documentation

The [LTAP read-only slice](../../../docs/proposals/ltap-read-only-slice.md) defines the request, cursor, and provider contracts.

This README is the package-local distribution entry point. See the
[workspace docs](../../../docs/README.md),
[current conformance target](../../../docs/conformance/CURRENT_TARGET.md),
[package catalog](../../../docs/developer/PACKAGE_CATALOG.md),
[package layout](../../../docs/developer/PACKAGE_LAYOUT.md), and
[SSOT registry](../../../.ssot/registry.json).

### Related Packages

`tigrbl-ops-ltap` owns resources, paging, and provider contracts.

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-engine-iceberg](https://pypi.org/project/tigrbl-engine-iceberg/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Add adapter regressions to the local Iceberg test fixture with a writer separate from the reader.

### Development Setup

Run `uv sync --all-packages --all-groups` at the repository root before running the relevant pytest suite.

### Notes for Maintainers

Keep PyIceberg-specific semantics inside the adapter.

---

## Governance

### Ownership and Decision Making

Tigrbl maintainers review changes to the package contract and corresponding compatibility tests.

### Standards and Policies

Follow the [workspace README policy](../../../tools/readme/POLICY.md) and record behavioral evidence in SSOT.

### Lifecycle and Migration

Applications opt in explicitly to this read-only development package.

---

## License and Attribution

### License

<!-- readme-standards:begin license -->
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/090_engines/tigrbl_engine_iceberg/NOTICE) for attribution.
<!-- readme-standards:end notices -->
