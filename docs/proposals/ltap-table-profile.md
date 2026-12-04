# Proposal Draft: LTAP Table Profile for Tigrbl

Status: proposal draft. The operations, spec names, and routes below describe
proposed behavior. Tigrbl currently ships separate OLTP, OLAP, realtime, and
WebTransport operation packs.

## Table profile

Lake Transactional/Analytical Processing (LTAP) combines row-serving operations,
analytical queries, and explicit lake table lifecycle operations. A custom
`TableProfileSpec` composes existing OLTP and OLAP operations with
`tigrbl-ops-ltap`. `OpSpec` owns operation identity, schemas, handlers,
transaction scope, and transport bindings. The effective engine owns table
state, commit history, snapshots, and maintenance execution.

Reuse row CRUD, bulk CRUD, `count`, `exists`, `aggregate`, and `group_by`.
Keep historical reads on the existing `read`, `list`, `aggregate`, and
`group_by` operations through an explicit `as_of_snapshot` selector.
Resolve the selector once for a query and keep it fixed across pagination.
A backend can use its native version as an opaque snapshot selector. If one
logical table routes across different engines, historical queries and snapshot
metadata require a shared snapshot identity that the selected engine can
resolve. Reject unsupported selectors explicitly.

## Current Baseline

The live `TableProfileSpec` registry has separate built-ins for OLTP and OLAP:

| Current profile | Selected operation targets |
| --- | --- |
| `oltp`, `rest_oltp`, `jsonrpc_oltp`, `rest_jsonrpc_oltp` | `create`, `read`, `update`, `replace`, `merge`, `delete`, `list`, `count`, `exists` |
| `olap`, `rest_olap`, `jsonrpc_olap`, `rest_jsonrpc_olap` | `read`, `list`, `count`, `exists`, `aggregate`, `group_by` |
| `rest_bulk_crud`, `jsonrpc_bulk_crud` | `create`, `read`, `update`, `replace`, `delete`, `list`, `bulk_create`, `bulk_update`, `bulk_replace`, `bulk_delete` |
| realtime and stream profiles | `publish`, `subscribe`, `tail`, `upload`, `download`, `append_chunk`, `send_datagram`, `checkpoint` depending on transport profile |

`OpSpec.TargetOp` currently includes CRUD, bulk CRUD, analytical query,
realtime/streaming, `checkpoint`, and `custom`. It does not include
`optimize`, `compact`, `vacuum`, `snapshot`, `expire_snapshots`,
`rewrite_manifests`, `ingest_file`, or other lake-maintenance verbs as
first-class targets.

## Built into tigrbl-ops-ltap

These ten operations have shared request, response, and error contracts.
Each operation is available on a table only when its effective engine
implements the contract.

| Op | Contract |
| --- | --- |
| `list_snapshots` | Page through retained snapshots. Return IDs, commit times, and lineage where available. |
| `get_snapshot` | Read metadata for a specific snapshot, or resolve the current head when the ID is omitted. |
| `rollback_to_snapshot` | Atomically move the head to a retained ancestor. Require `expected_head` and return a conflict when the actual head differs. |
| `expire_snapshots` | Apply retention policy to history, honoring protected references. Provide a dry run and re-evaluate protection when applying the policy. |
| `compact` | Rewrite physical storage while preserving logical rows. Accept a partition scope when supported. |
| `analyze_stats` | Refresh query-planning statistics for the table or a supported scope. |
| `read_changes` | Page through a bounded change range `(from_snapshot, to_snapshot]`. Require the requested change mode and reject unsupported modes or unavailable history. |
| `list_snapshot_refs` | Page through named snapshot references with their type, target, and available retention metadata. |
| `create_tag` | Name a specific retained snapshot and apply an explicit retention policy. |
| `drop_tag` | Remove a tag reference. Snapshot expiration remains governed by retention policy. |

For `read_changes`, advertise per-commit and net changes separately and bind
continuation tokens to the table, endpoints, and mode. A version identifies
a position in commit history. A snapshot identifies a stable, queryable table
state. Engine commits publish snapshots. A stream or job checkpoint identifies
durable consumer progress and may carry a snapshot or cursor; it remains on the
stream or job surface.

## Engine- or catalog-specific operations

Expose these as custom actions when the backend implements them. The backend
owns the request schema and guarantees for each extension.

| Ops | Backend contract |
| --- | --- |
| `diff_snapshots` | Compare endpoint states under engine-defined row identity, schema, or file comparison rules. |
| `create_branch`, `drop_branch`, `fast_forward_branch`, `cherry_pick_snapshot` | Manage writable lineages and apply the engine's promotion and conflict rules. |
| `ingest_files`, `replace_partitions` | Import or replace data under format-specific validation, file ownership, and partition semantics. |
| `rewrite_manifests`, `remove_orphan_files` | Rewrite format metadata or clean abandoned files under engine-specific rules for in-flight writes. |
| `get_table_metadata`, `alter_schema`, `alter_partition_spec` | Inspect and evolve table metadata through the engine or catalog administration surface. |

Other physical strategies, such as clustering or Z-ordering, can be
engine-specific compaction strategies or custom actions. Treat a format's
`vacuum` command according to its actual retention and cleanup semantics.

## Lifecycle Semantics Beyond OLTP and OLAP

OLTP operations are usually short, transactional, and row-oriented. OLAP
operations are usually read-heavy and scan-oriented. LTAP needs additional
lifecycle semantics because one table may mix foreground row traffic with
background or operator-driven maintenance.

### 1. Foreground Versus Maintenance Class

Every LTAP op should identify whether it is foreground serving, analytical
query, metadata inspection, or maintenance:

```python
extra={
    "ltap": {
        "class": "maintenance",
        "action": "optimize",
        "foreground_safe": False,
    }
}
```

This lets planners and operators reason about scheduling without embedding
policy in atom names.

### 2. Concurrency and Blocking Policy

LTAP ops need a scheduling signal for how they interact with concurrent
serving traffic:

```python
extra={
    "ltap": {
        "tx_block_policy": "allow_reads_block_writes",
        "lock_level": "table_metadata",
        "estimated_cost": "high",
    }
}
```

These fields are not correctness guarantees by themselves. They are scheduling
and blast-radius metadata that engines and runtimes can validate against
capability dictionaries.

### 3. Atomicity and Rollback Expectations

Some lake operations are atomic metadata swaps; others are best-effort physical
maintenance. The public op should say which one it expects:

```python
extra={
    "ltap": {
        "atomicity": "metadata_commit",
        "rollback": "snapshot_reference",
    }
}
```

Candidate values:

| Field | Candidate values |
| --- | --- |
| `atomicity` | `row_tx`, `metadata_commit`, `idempotent_best_effort`, `none` |
| `rollback` | `transaction`, `snapshot_reference`, `compensating_op`, `none` |

### 4. Point-in-Time Query Coordinates

LTAP should use `SessionSpec` for consistency coordinates where possible:

- `as_of_ts`
- `min_lsn`
- `consistency`
- `staleness_ms`
- `page_snapshot`

If snapshot IDs become first-class, they should be added to session/query
policy deliberately rather than hidden in handler-specific payloads.

### 5. Observable Maintenance State

Long-running maintenance should not pretend to be ordinary synchronous CRUD.
An LTAP maintenance op can remain request-response only when the engine can
finish within bounded request limits. Otherwise it should return an operation
handle, emit status through a separate op, or bind to an accepted streaming
surface.

Initial proposal:

| Maintenance shape | Suggested Tigrbl surface |
| --- | --- |
| Fast metadata inspection | `custom` op with request-response binding |
| Bounded maintenance command | `custom` op returning status payload |
| Long-running maintenance | explicit job/status proposal, not in scope here |
| Continuous table change stream | existing realtime/stream `tail` or `subscribe`, not an LTAP-only feature |

## Engine capabilities in tigrbl_core._spec

PR #93's `MigrationCapabilities` is a useful precedent for immutable, versioned
guarantees supplied by the provider. Keep migration guarantees in their own
model. For general engine support, extend the existing `capabilities.py`
with a typed `EngineCapabilities` view. Normalize the existing storage fields
such as transactions, read-only enforcement, and isolation levels. Give the
typed model optional domain capability sections and keep `EngineSpec.supports()`
compatible with its existing dictionary keys and plugin extensions.

Add a typed `EngineSpec.capabilities()` accessor over the existing registration
path. Resolve the registration once per inspection, preserve existing
registration compatibility, and keep capability discovery side-effect free.
An absent capability means unsupported. A provider that declares malformed
metadata or raises while advertising capabilities produces an explicit
discovery error rather than being treated as a provider with no capability.
Expose known optional registration hooks through small structural protocols so
legacy registrations still satisfy the base `EngineRegistration` contract.

General capabilities describe an engine configuration. Resolve LTAP guarantees
against the actual catalog and table as well, since the same engine can open
read-only tables and tables with different formats or histories. Bind the
effective capability result to that provider and table. Recheck dynamic
preconditions such as the current head and protected references inside the
provider operation, under the same atomic boundary as the change.

## Engine operation capabilities in tigrbl_core._spec

Add a small frozen `EngineOpCapability` and `EngineOpRequirement` in
`engine_op_capabilities.py`. The offer contains a semantic capability ID, a
`contract_version` validated as a SemVer string such as `1.0.0`, and supported
options and guarantees. The requirement declares the same ID, a SemVer
`contract_version`, and mandatory guarantees. Validate versions when the
specs are constructed and serialize them as strings.
Keep LTAP-specific option types, capability IDs, and compatibility rules with
the LTAP contracts. Core owns the matching mechanism and has no dependency on
lake formats or concrete engine packages.

Add `OpSpec.engine_requirements` as a tuple defaulting to empty. Carry it
through operation builders and serialization so direct declarations and
generated profiles compile the same way. Start with exact version matching;
compatible version ranges can be added later. Use stable IDs such as
`ltap.read_changes` and `ltap.rollback_to_snapshot` because different bindings
and aliases may reference the same capability. A snapshot selector on a normal
OLAP op requires snapshot-read support only when the caller uses the selector
or the binding explicitly promises it. Ordinary analytical reads keep the
existing engine requirements.

Pair each capability offer with its execution binding in the same registered
provider. Validate that an advertised op has a handler. Resolve the actual
engine with the existing op, table, router, and app precedence before deciding
exposure. Fail binding for a required unsupported op; omit unsupported
optional profile ops from route, RPC, and docs projection. Validate
request-dependent modes and live preconditions at execution. Storage facts
such as `transactional=True` are insufficient by themselves to establish
snapshot reads, safe rollback, or a change feed.

## Public surface

For a data table such as `Order`, historical selectors are query inputs,
for example `GET /orders?as_of_snapshot=123`. Add explicit collection
actions such as `POST /orders/_ops/compact` and
`POST /orders/_ops/analyze_stats`. Keep bounded `read_changes` on the data
table with its own schema and pagination contract.

Expose snapshot metadata as the `TableSnapshot` resource at
`/tables/{table_id}/snapshots`. Use its list and read bindings for
`list_snapshots` and `get_snapshot`. Expose rollback as a member action and
expiration as a collection action. Use a sibling snapshot reference collection
for listing refs and creating or dropping tags. The provider or catalog owns
snapshot history; this resource represents its metadata. Use explicit action
bindings for state changes and report an operation handle when maintenance
runs asynchronously.

## Package implementation outline

1. Create `pkgs/060_ops/tigrbl_ops_ltap` using the neighboring operation packs
   for workspace membership, package metadata, exports, README examples, and
   tests. Define typed request and result schemas, stable capability IDs,
   operation declarations, and a provider protocol. Keep storage SDKs in
   `090_engines`.
2. Add the typed capabilities and registry adapters in `tigrbl_core._spec`
   and wire validation into existing operation binding. Build LTAP actions
   with `target="custom"` first. Use a custom profile and explicit
   `OpSpec` bindings so the experiment fits the current compiler and docs
   pipeline. Apply operation authorization to history and maintenance. When
   an action owns a native catalog transaction, declare that boundary and
   skip the standard row persistence phase.
3. Implement snapshot discovery and pinned reads for one engine adapter.
   Prove stable reads across concurrent commits and pagination, and consistent
   REST, JSON-RPC, and generated documentation for the enabled operations.
4. Add change reads and tag lifecycle. Verify range boundaries, stable
   pagination, history gaps, and tag retention. Then implement atomic
   rollback, expiration, compaction, and statistics refresh as the adapter
   proves each contract. For maintenance that outlives a request, return a job
   handle through a shared status surface.
5. Run a shared provider conformance suite against the first adapter. Cover
   unsupported capabilities, scope overrides, concurrent commits, retries,
   stale expected heads, retention protection, and logical row preservation
   after compaction. Compare a second adapter before promoting portable
   LTAP verbs into `TargetOp` or shipping a built-in `LtapTable`.

References: [Tigrbl PR #93](https://github.com/tigrbl/tigrbl/pull/93),
[Iceberg format specification](https://iceberg.apache.org/spec/), and
[Iceberg procedures](https://iceberg.apache.org/docs/latest/spark-procedures/).
