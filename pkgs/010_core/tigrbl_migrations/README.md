# tigrbl-migrations

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-migrations</strong></p>
<p align="center">Component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-migrations/"><img alt="pypi: tigrbl-migrations" src="https://img.shields.io/pypi/v/tigrbl-migrations?labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml"><img alt="Source version: 0.4.10" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.10&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml"><img alt="Python: &gt;=3.11,&lt;3.16" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.11%2C%3C3.16&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml"><img alt="Layer: 010_core" src="https://img.shields.io/static/v1?label=Layer&amp;message=010_core&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/README.md#lifecycle-and-migration"><img alt="Lifecycle: active" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=active&amp;labelColor=1E293B&amp;color=166534"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-migrations/"><img alt="Monthly PyPI downloads: tigrbl-migrations" src="https://img.shields.io/pypi/dm/tigrbl-migrations?labelColor=1E293B&amp;color=0E7490"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/README.md"><img alt="README hits: tigrbl-migrations" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/010_core/tigrbl_migrations/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Generic component manifests, migration DAGs, schema ownership, ledgers, and
deployment locks for Tigrbl storage packages.

The package deliberately contains no identity-specific tables and does not
discover every installed component implicitly. Applications compose explicit
`StorageManifest` instances, validate their dependency and ownership graph,
and ask `MigrationOrchestrator` for a deterministic plan.

Manifest format compatibility is governed independently from the Python
artifact version by `[tool.tigrbl.manifest].version` in `pyproject.toml`.

### Why This Package

Use this project for component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl.

### When to Use

Choose this project when its stated surface matches your task. Examples and
experimental integrations do not imply production support for every transport.

### Features

- `StorageComposition`: declared in tigrbl_migrations/composition.py
- `MigrationError`: Base class for migration contract failures.
- `ManifestError`: A component or storage manifest is malformed or incompatible.
- `GraphError`: A migration graph is incomplete, cyclic, or has invalid heads.
- `OwnershipError`: Database object ownership is missing, duplicated, or invalid.
- `LedgerError`: The persistent migration ledger is inconsistent.
- `LockError`: A migration execution lock cannot be acquired or released safely.
- `MigrationLedger` defines the logical revision, ownership, execution and lock operations.

Each provider declares `capabilities` matching its registration. The executor
checks the requested direction, durable ledger and writer lock before opening
a writer. Atomic providers also guarantee transactional DDL and rollback.
A `forward_only` provider must explicitly disable those guarantees. Every
upgrade in that mode requires `--acknowledge-forward-only`, even for a
revision with a downgrade callback. A pending execution blocks new upgrades
until an operator reconciles the actual database state with the ledger.
The executor never infers that DDL was undone from an unchanged ledger.

An engine supplies `MigrationProvider.transaction()`, `ledger(connection)` and
`inspect_ledger()`. Read-only inspection returns no ledger for an empty store.
The engine owns storage layout, DDL, parameter binding and transaction isolation.
Providers that support backfills also implement `BackfillProvider` for checkpoints
and cutover receipts. The orchestrator uses these contracts without selecting a
backend. Snapshot read operations are independent of migration support.

### Non-Goals

`tigrbl-migrations` owns component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl. Its imports do not by themselves configure credentials, deploy a service, or certify the behavior of its consumers. Dependencies and neighboring packages retain their own documented responsibilities.

---

## Getting Started

### Prerequisites

Python `>=3.11,<3.16` is required. The [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml) declares runtime dependencies including `packaging`. Read the example’s inputs and service requirements before execution.

### Installation

#### uv

<!-- readme-standards:begin installation.uv -->
```bash
uv add tigrbl-migrations
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
```bash
python -m pip install tigrbl-migrations
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
```bash
poetry add tigrbl-migrations
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/docs/readme/quick_start.py).

```python
from tigrbl_migrations import StorageManifest, Migration
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

The example demonstrates the documented `tigrbl-migrations` source boundary or workflow. Complete its required configuration first. README CI checks the maintained source’s syntax and declarations; it does not claim that external services or the application workflow were exercised.

---

## Usage

### Common Workflows

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/docs/readme/usage.py).

```python
from tigrbl_migrations import StorageManifest, Migration
```
<!-- readme-standards:end example.usage -->

The walkthrough above is retained. The entry surface can be loaded with:

### Configuration

Configure `tigrbl-migrations` through the APIs in [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tigrbl_migrations/__init__.py); its [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml) describes installation requirements, not an implicit service configuration. No additional package-global configuration contract is inferred from dependencies.

### Error Handling

The inspected `tigrbl-migrations` source raises `GraphError`, `LedgerError`, `LockError`, `ManifestError`, `MigrationError`, `OwnershipError`. Handle these at the calling boundary and consult the implementation for the triggering conditions.

### Best Practices

Use the explicit `tigrbl-migrations` imports documented below and keep collaborator configuration with the caller. Run the package’s relevant tests after changing `ComponentManifest`, `DatabaseObject`, `DeploymentLock`, `GraphError`, `LedgerError`, `LockError`, `LockedComponent`, `MANIFEST_VERSION`, `ManifestError`, `Migration`, `MigrationError`, `MigrationGraph`, `MigrationKind`, `MigrationLedger`, `MigrationOrchestrator`; an import or successful installation alone does not establish its runtime guarantees.

---

**Transactional execution**

Use a configured Tigrbl engine spec to obtain its migration provider.
`EngineSpec.supports()["migrations"]` describes the capabilities of that
configuration. The reference providers support file-backed SQLite and synchronous
PostgreSQL. A migration callback runs in the provider transaction and must leave
transaction control to the executor.

Pass the provider, current composition, revisions, and artifact versions to
`MigrationExecutor`. Downgrade also takes a historical composition for the
installed components so it can restore the corresponding schema ownership.
Standard revisions with authored, reversible callbacks can be downgraded.
A callback failure aborts the transaction. Use the reported execution ID to
reconcile a lost acknowledgement or confirm rollback.

A downstream can expose the executor from a module-level factory:

```text
tigrbl migrations --executor my_app.storage:executor upgrade
tigrbl migrations --executor my_app.storage:executor downgrade --to my_app.storage:previous
tigrbl migrations --executor my_app.storage:executor rollback --execution <id>
tigrbl migrations --executor my_app.storage:executor status
```

To apply migrations on boot, pass `startup_migrations=executor.upgrade` to
`TigrblApp` and run the application with ASGI lifespan enabled. HTTP requests
receive 503 until startup completes. A forward-only migration requires explicit
acknowledgement in the downstream startup callback.

The `Backfill` coordinator requires participating source writers to call
`capture` in their write transaction and to share a writer barrier with the
provider. Batches checkpoint their own progress. `activate` verifies completion
under the barrier and returns a generation receipt that a deployment controller
can check against candidate and fallback applications.

## Package Boundary

### What It Owns

Component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl.

### Public API and Import Surfaces

StorageManifest, Migration, MigrationOrchestrator, and StorageComposition. See the project source and existing examples above for supported call signatures.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

The direct installation dependencies of `tigrbl-migrations` are `packaging`. These declarations do not imply automatic provider selection. Pass collaborators through the explicit constructors or call signatures in [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tigrbl_migrations/__init__.py).

### Protocol Consumers

Direct consumers in this checkout’s package manifests include `tba-storage-access-governance`, `tba-storage-attestation`, `tba-storage-audit`, `tba-storage-authentication`, `tba-storage-authority-graph`, `tba-storage-authorization-policy`, `tba-storage-certificate`, `tba-storage-claims`, `tba-storage-consent`, `tba-storage-core`, `tba-storage-delegation`, `tba-storage-did`, `tba-storage-digital-credential`, `tba-storage-federation`, `tba-storage-gnap`. These edges describe declared dependencies, not protocol-conformance evidence.

### Extensions

For `tigrbl-migrations`, use the source-declared public interfaces (`ComponentManifest`, `DatabaseObject`, `DeploymentLock`, `GraphError`, `LedgerError`, `LockError`, `LockedComponent`, `MANIFEST_VERSION`, `ManifestError`, `Migration`, `MigrationError`, `MigrationGraph`, `MigrationKind`, `MigrationLedger`, `MigrationOrchestrator`) when composing or extending behavior. Its entry-point section below is authoritative for registered plugins; no additional extension loader is inferred from the package name.

---

## Operations and Readiness

### Operational Requirements

Operate `tigrbl-migrations` according to its actual entry points and collaborators. The dependency and Python requirements in the [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml) are prerequisites; deployment topology, credentials, and readiness remain the responsibility of the consuming application unless explicitly documented above.

### Health and Observability

This README does not establish a standalone health endpoint for `tigrbl-migrations`. Observe the concrete caller’s results, exceptions, and existing test reports. An application that embeds this package must define its own health and telemetry contract.

### Security and Resource Limits

Apply the input, credential, and resource constraints implemented in [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tigrbl_migrations/__init__.py). The `tigrbl-migrations` README gate is a documentation check, not a security review or a substitute for the implementation’s limits and caller authorization.

### Compatibility

This source version of `tigrbl-migrations` declares Python `>=3.11,<3.16`. Consult its dependency constraints before upgrading. Source-version and registry-version badges have separate meanings; this migration makes no additional platform or interoperability certification claim.

---

## Verification

### Tests

Run `python -m pytest docs/readme/test_examples.py` from the `tigrbl-migrations` package directory for the maintained example source checks (Python compilation and non-Python file presence). Existing package tests include:

- [tests/test_composition.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tests/test_composition.py)
- [tests/test_graph.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tests/test_graph.py)
- [tests/test_provider_contract.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tests/test_provider_contract.py)
- [tests/test_manifests.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tests/test_manifests.py)
- [tests/test_protocol_version.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tests/test_protocol_version.py)

The repository README gate also checks the required heading tree, metadata, managed fragments, and referenced files.

### Certification Status

No independent release qualification is claimed by this README. Inspect current
repository test results and the applicable release gates before deployment.

### Evidence

The [README standards CI](https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml) records mechanical documentation results for its tested commit. The [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tigrbl_migrations/__init__.py) and example sources support the package-boundary description; external runtime behavior requires its own test evidence.

---

## FAQ

### Why

**Why select this package?** `tigrbl-migrations` provides component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl; use its own API boundary rather than assuming neighboring packages are bundled or configured automatically.

### How

**How do I start?** Install or synchronize the environment under Getting Started, follow the maintained example for `tigrbl-migrations`, and consult [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/tigrbl_migrations/__init__.py) for the exact types and signatures involved.

### When

**When should I validate an upgrade?** Recheck `tigrbl-migrations` whenever its source version, declared collaborators, configuration, or caller changes. Run relevant behavioral tests in addition to the README gate before promotion.

---

## Documentation and Related Packages

### More Documentation

- [Tigrbl documentation](https://github.com/tigrbl/tigrbl/tree/master/docs)
- [Project source](https://github.com/tigrbl/tigrbl/tree/master/pkgs/010_core/tigrbl_migrations)

### Related Packages

See [the workspace package catalog](https://github.com/tigrbl/tigrbl/tree/master/pkgs)
and the dependencies in [pyproject.toml](pyproject.toml).

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-migrations](https://pypi.org/project/tigrbl-migrations/)
<!-- readme-standards:end project-links -->

Report reproducible issues at [GitHub](https://github.com/tigrbl/tigrbl/issues)
or discuss usage on [Discord](https://discord.gg/K4YTAPapjR).

---

## Contributing

### How to Contribute

Follow the [contribution guide](https://github.com/tigrbl/tigrbl/blob/master/CONTRIBUTING.md) and include a focused example or regression for changes to `tigrbl-migrations`. Keep package behavior, its documented boundary, and its tests aligned.

### Development Setup

Work from the `pkgs/010_core/tigrbl_migrations` checkout. Synchronize its declared development environment with uv, then run the relevant package tests and `python -m pytest docs/readme/test_examples.py`. The repository’s dedicated README job installs `readme-standards==0.1.3` without resolving unrelated runtime packages.

### Notes for Maintainers

**What is tigrbl-migrations?**

Component manifests, migration DAGs, schema ownership, ledgers, and deployment locks for Tigrbl.

**When should I install tigrbl-migrations?**

Use it when your application or development task needs the surface described below.
Examples and experimental projects should be run from this checkout.

**Who is tigrbl-migrations for?**

Tigrbl maintainers and application developers working with this project’s APIs.

**Where does tigrbl-migrations fit?**

Source: `pkgs/010_core/tigrbl_migrations` in the Tigrbl workspace.

**How does tigrbl-migrations work?**

StorageManifest, Migration, MigrationOrchestrator, and StorageComposition. The examples and implementation above describe the configuration and execution flow.

**Install**

From the repository root:

```console
uv sync --project pkgs/010_core/tigrbl_migrations
```

**Surface Coverage**

| Surface | Value |
| --- | --- |
| Project | `tigrbl-migrations` |
| Python requirement | `>=3.11,<3.16` |
| Python range | 3.11 \| 3.12 \| 3.13 \| 3.14 \| 3.15 |
| Source/import surface | `tigrbl_migrations` |

Supported Python versions: 3.11 | 3.12 | 3.13 | 3.14 | 3.15.

**Workspace documentation**

This README is the package-local distribution entry point. See [workspace documentation](../../../docs/README.md), [current conformance target](../../../docs/conformance/CURRENT_TARGET.md), [package catalog](../../../docs/developer/PACKAGE_CATALOG.md), [package layout](../../../docs/developer/PACKAGE_LAYOUT.md), and [SSOT registry](../../../.ssot/registry.json).

---

## Governance

### Ownership and Decision Making

Changes to `tigrbl-migrations` follow the maintainer review process of [tigrbl/tigrbl](https://github.com/tigrbl/tigrbl) and its contribution guide. Author attribution remains in the [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/pyproject.toml); this README does not assign new publishing or administrative authority.

### Standards and Policies

`tigrbl-migrations` follows the versioned [package-guide-v1 outline](https://github.com/groupsum/readme-standards/blob/master/docs/outline.md). All fixed headings, hierarchy, order, separators, and package-specific branding are checked by CI; reviewers assess the accuracy and usefulness of authored claims.

### Lifecycle and Migration

`MigrationLedger` is now a protocol. Replace direct ledger construction with
`provider.ledger(connection)` inside a provider transaction. Custom providers
must declare `capabilities` and implement `inspect_ledger()` and `ledger(connection)` in addition to
`transaction()`. Engines using the shared SQL implementation can inherit
`tigrbl_concrete.engine.sql_provider.SQLMigrationProvider` and implement their
native transaction and read-only inspection contexts.

The file-backed provider moved to `tigrbl_engine_sqlite.SQLiteMigrationProvider`.
The SQL lifecycle test helper moved to
`tigrbl_concrete.engine.sql_testing.assert_transactional_migration_lifecycle`.
Upgrade the provider packages and the migration runner together.

Source and published versions are identified separately in the branding badges above. This change standardizes documentation and adds a development-only gate; it does not publish a new runtime version or declare a previously unpublished package released. Preserve explicit deprecation and replacement instructions where present.

---

## License and Attribution

### License

<!-- readme-standards:begin license -->
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/LICENSE).
<!-- readme-standards:end license -->

[Apache 2.0](LICENSE). See [NOTICE](NOTICE) for attribution.

![License](https://img.shields.io/badge/license-Apache%202.0-525252)

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/010_core/tigrbl_migrations/NOTICE) for attribution.
<!-- readme-standards:end notices -->
