# tigrbl-ops-ltap

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-ops-ltap</strong></p>
<p align="center">Read-only lake table and snapshot operations for Tigrbl</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-ops-ltap/"><img alt="pypi: tigrbl-ops-ltap" src="https://img.shields.io/pypi/v/tigrbl-ops-ltap?labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/pyproject.toml"><img alt="Source version: 0.4.9" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.9&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/pyproject.toml"><img alt="Layer: 060_ops" src="https://img.shields.io/static/v1?label=Layer&amp;message=060_ops&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-ops-ltap/"><img alt="Monthly PyPI downloads: tigrbl-ops-ltap" src="https://img.shields.io/pypi/dm/tigrbl-ops-ltap?labelColor=1E293B&amp;color=0E7490"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/README.md"><img alt="README hits: tigrbl-ops-ltap" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/060_ops/tigrbl_ops_ltap/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/docs/readme/test_examples.py"><img alt="Tests: pytest suite" src="https://img.shields.io/static/v1?label=Tests&amp;message=pytest%20suite&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Use an LTAP provider to expose a catalog-backed snapshot list, snapshot lookup,
and snapshot-pinned row reads. Configure an explicit table inventory, a scope
resolver and an application operation authorizer. All bindings are read-only.

Create a resource with `LtapTable.bind(service, table_id="orders", name="Order",
path="/orders")` and mount it with `app.include_table`. Mount one
`SnapshotTable.bind(service)` resource for the shared inventory. Configure
JSON-RPC on the same application to publish the matching methods.

The scope resolver receives the authenticated principal, semantic capability ID,
public table ID, and validated request. Return an `AccessScope` with the
effective column projection and row equalities, or deny the action. Data lists
can pin a historical snapshot across pages and require the corresponding history
permission. The default cursor store is bounded and local to the application
process. Use the same store for all requests in a paged result.

### Why This Package

Share one versioned provider contract across data and catalog resources.

### When to Use

Use it for applications that serve historical row reads and snapshot metadata backed by a versioned catalog.

### Features

List and look up snapshots, pin reads and pages to a snapshot, and mount matching REST and JSON-RPC operations.

### Non-Goals

Write and maintenance operations are outside the read-only scope.

---

## Getting Started

### Prerequisites

Use Python 3.11 through 3.15 and synchronize dependencies from the workspace root.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
```bash
uv add tigrbl-ops-ltap
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
```bash
python -m pip install tigrbl-ops-ltap
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
```bash
poetry add tigrbl-ops-ltap
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/docs/readme/quick_start.py).

```python
from tigrbl_ops_ltap.contracts import SnapshotList

request = SnapshotList(table_id="orders", page_size=25)
assert request.table_id == "orders"
assert request.cursor is None
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The request validates the public table ID and page size and starts without a cursor.

---

## Usage

### Common Workflows

Install `tigrbl` for the application and table classes in this example.

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/docs/readme/usage.py).

```python
from tigrbl import LtapTable, SnapshotTable
from tigrbl_ops_ltap import LtapService


def mount_ltap(app, provider, resolve_scope):
    service = LtapService({"orders": provider}, resolve_scope)
    orders = LtapTable.bind(service, table_id="orders", name="Order", path="/orders")
    app.include_table(orders, prefix="")
    app.include_table(SnapshotTable.bind(service), prefix="")
```
<!-- readme-standards:end example.usage -->

### Configuration

Set `expose_changes=True` when binding a table to expose
`POST /orders/_ops/read_changes` and the JSON-RPC method `Order.read_changes`.
The provider must advertise a compatible `ltap.read_changes` offer.
Send `from_snapshot`, `to_snapshot`, and `mode="append_only"`. The lower
bound is exclusive and the upper bound is inclusive. Reuse the same
parameters and page size with each returned cursor. The scope resolver
authorizes `ltap.read_changes` independently of historical row reads.

Configure one provider per table ID, an application authorizer, and a scope resolver for row and column permissions.

### Error Handling

Restart on an unavailable continuation. Missing snapshots and rows use the resource unavailable outcome.

### Best Practices

Keep the same cursor store and page size for every page of a result.

---

## Package Boundary

### What It Owns

The package owns request and response types, authorization scope, pagination, and provider-independent operations. The concrete package declares the resources.

### Public API and Import Surfaces

Import `AccessScope`, `CursorStore`, `LtapService`, and `RegisteredTableProvider` from `tigrbl_ops_ltap`. Import `LtapTable` and `SnapshotTable` from `tigrbl_concrete` or `tigrbl`.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

The application supplies the provider inventory, scope resolver, and optional cursor store.

### Protocol Consumers

Tigrbl uses the resource declarations to project REST, JSON-RPC, OpenAPI, and OpenRPC.

### Extensions

A provider may bind operation handlers through `EngineSpec` or supply the same typed bindings directly.

---

## Operations and Readiness

### Operational Requirements

Mount the resources in a Tigrbl application with the protected operation authorizer enabled.

### Health and Observability

Use the host application's request outcomes and provider telemetry for health and latency.

### Security and Resource Limits

The service reauthorizes every page and binds opaque cursors to the operation, principal, tenant, and policy.

### Compatibility

New providers must match the semantic capability IDs, exact contract versions, and required guarantees.

---

## Verification

### Tests

Run the [example tests](./docs/readme/test_examples.py) and the [Iceberg integration suite](../../090_engines/tigrbl_engine_iceberg/tests/test_ltap.py).

### Certification Status

The package is a development preview. The SSOT registry records the local integration evidence.

### Evidence

See the [read-only slice](../../../docs/proposals/ltap-read-only-slice.md) and its real-catalog acceptance tests.

---

## FAQ

### Why

Pinned pages keep one stable view while another request commits changes.

### How

Bind `LtapTable` for each configured table and mount one `SnapshotTable` catalog resource. Its public name defaults to `TableSnapshot`. Each record describes one snapshot of the selected table with `snapshot_id`, `committed_at`, and `parent_snapshot_id`. Read the source rows through `LtapTable` with `as_of_snapshot`. No replica table is created.

### When

Configure LTAP when a client must read the same table version across requests.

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

`tigrbl-core` defines capability types. `tigrbl-engine-iceberg` implements the first provider.

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-ops-ltap](https://pypi.org/project/tigrbl-ops-ltap/)
<!-- readme-standards:end project-links -->

---

## Contributing

### How to Contribute

Exercise changes in the resource requests and provider contract through both transport bindings.

### Development Setup

Run `uv sync --all-packages --all-groups` at the repository root before running the relevant pytest suite.

### Notes for Maintainers

Keep storage SDK dependencies in provider packages.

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
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/LICENSE).
<!-- readme-standards:end license -->

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/060_ops/tigrbl_ops_ltap/NOTICE) for attribution.
<!-- readme-standards:end notices -->
