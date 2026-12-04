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

## Proposed Table Shape

Prototype LTAP as a namespaced custom `TableProfileSpec` with `role="concrete"`.
The package can compose the existing OLTP, OLAP, and bulk CRUD operation
declarations and add lake operations whose engines supply handlers. Deduplicate
shared operations such as `read` and `list` by alias when composing the profile.

| Family | Profile defaults |
| --- | --- |
| Row-serving | `create`, `read`, `update`, `replace`, `merge`, `delete`, `list`, `count`, `exists`, `bulk_create`, `bulk_update`, `bulk_replace`, `bulk_merge`, `bulk_delete` |
| Analytical | `read`, `list`, `count`, `exists`, `aggregate`, `group_by` |
| Lake maintenance and metadata | Declare the built-ins below using `target="custom"` during the prototype. Bind data operations on the data table and snapshot and reference operations on their own resources. |

### LtapTable example

This example uses the current class and profile API with four representative
operations. The application supplies `compact_orders`, a handler backed by its
engine adapter. The adapter owns the native catalog transaction for compaction.

```python
from dataclasses import replace

from tigrbl import Table
from tigrbl.types import Column, String
from tigrbl_core._spec import HttpRestBindingSpec, OpSpec, TableProfileSpec

from myapp.storage import compact_orders


class LtapTable(Table):
    __abstract__ = True
    TABLE_PROFILE = TableProfileSpec(
        kind="example.ltap",
        role="concrete",
        custom=True,
        namespace="example",
        docs_exposure="declared",
        runtime_exposure="declared",
    )


def rest(method, path):
    return (HttpRestBindingSpec("http.rest", (method,), path),)


class Order(LtapTable):
    __tablename__ = "orders"
    id = Column(String, primary_key=True)

    TABLE_PROFILE = replace(
        LtapTable.TABLE_PROFILE,
        ops=(
            OpSpec(
                alias="create", target="create", arity="collection",
                bindings=rest("POST", "/orders"),
            ),
            OpSpec(
                alias="read", target="read", arity="member",
                bindings=rest("GET", "/orders/{item_id}"),
            ),
            OpSpec(
                alias="aggregate", target="aggregate", arity="collection",
                bindings=rest("POST", "/orders/_ops/aggregate"),
            ),
            OpSpec(
                alias="compact", target="custom", arity="collection",
                bindings=rest("POST", "/orders/_ops/compact"),
                handler=compact_orders, tx_scope="none", persist="skip",
            ),
        ),
    )
```

The custom profile uses explicit per-op bindings because each operation has
its own route. The later LTAP package would supply reusable schemas and
declarations. Engine capability matching would control which of those
declarations a table exposes.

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

## Snapshot Resource and REST Shape

The snapshot control plane exposes table history and retention actions.
Snapshots should be exposed as table-like resources when callers need to list,
read, filter, aggregate, or act on snapshot metadata. Snapshot reads against the
data table should remain parameters on existing read/query operations.

### LTAP Data Table

Example resource: `Order` at `/orders`.

Proposed table operations:

```text
create
read
update
replace
merge
delete
list
count
exists
bulk_create
bulk_update
bulk_replace
bulk_merge
bulk_delete
aggregate
group_by
read_changes
compact
analyze_stats
```

Snapshot reads are not separate table operations. They are query coordinates on
existing read/query operations:

```text
read(as_of_snapshot=...)
list(as_of_snapshot=...)
aggregate(as_of_snapshot=...)
group_by(as_of_snapshot=...)
```

Proposed `http.rest` paths:

```text
POST   /orders
GET    /orders
GET    /orders/{item_id}
PATCH  /orders/{item_id}
PUT    /orders/{item_id}
DELETE /orders/{item_id}

GET    /orders/_ops/count
GET    /orders/_ops/exists
POST   /orders/_ops/bulk_create
PATCH  /orders/_ops/bulk_update
PUT    /orders/_ops/bulk_replace
PATCH  /orders/_ops/bulk_merge
DELETE /orders/_ops/bulk_delete
POST   /orders/_ops/aggregate
POST   /orders/_ops/group_by

POST   /orders/_ops/read_changes
POST   /orders/_ops/compact
POST   /orders/_ops/analyze_stats
```

As-of examples:

```text
GET  /orders/{item_id}?as_of_snapshot=123
GET  /orders?as_of_snapshot=123
POST /orders/_ops/aggregate
POST /orders/_ops/group_by
```

### TableSnapshot Resource

Example control-plane path: `/tables/{table_id}/snapshots`.

`TableSnapshot` represents snapshot metadata, not a copied data table. It may be
materialized in Tigrbl, read through from an engine/catalog, or maintained as a
hybrid cache over backend snapshot truth.

Proposed snapshot operations:

```text
list
read
count
exists
aggregate
group_by
rollback
expire
```

Do not expose `create`, `update`, or `delete` initially. Snapshots should be
produced by backend commits, compaction, imports, or retention flows. Manual
snapshot-row mutation is a later control-plane design problem.

Proposed `http.rest` paths:

```text
GET  /tables/{table_id}/snapshots
GET  /tables/{table_id}/snapshots/{snapshot_id}

GET  /tables/{table_id}/snapshots/_ops/count
GET  /tables/{table_id}/snapshots/{snapshot_id}/_ops/exists
POST /tables/{table_id}/snapshots/_ops/aggregate
POST /tables/{table_id}/snapshots/_ops/group_by

POST /tables/{table_id}/snapshots/{snapshot_id}/_ops/rollback
POST /tables/{table_id}/snapshots/_ops/expire
```

The metadata query bindings reuse existing public query names. The LTAP
package's `list_snapshots` and `get_snapshot` back `TableSnapshot.list` and
`.read`.
The engine or catalog supplies the metadata fields available for filtering,
aggregation, and grouping.

| Snapshot op | Behavior |
| --- | --- |
| `count` | Count retained metadata entries matching the filter. |
| `exists` | Return whether the specified snapshot ID is currently retained and addressable for this table. |
| `aggregate` | Summarize retained snapshot metadata, for example the earliest and latest commit times. |
| `group_by` | Group retained metadata by a supported field such as commit date or operation, and return measures for each group. |
| `rollback` | Invoke `rollback_to_snapshot`. Atomically move the head to the retained ancestor if `expected_head` still matches. |
| `expire` | Invoke `expire_snapshots`. Apply retention policy to eligible historical snapshots and preserve the current head and protected references. Support a dry run. |

The `/_ops/` segment is a proposed LTAP/control-plane REST convention for
non-CRUD actions. It avoids collisions with `{item_id}` and keeps action
semantics explicit.

The initial snapshot implementation focuses on four operations.

```text
TableSnapshot.list
TableSnapshot.read
TableSnapshot.rollback
TableSnapshot.expire
```

Data tables get:

```text
as_of_snapshot on read/list/aggregate/group_by
read_changes
compact
analyze_stats
```

`checkpoint` remains separate from snapshot semantics. A checkpoint is an
engine/runtime recovery or progress marker. A snapshot is a logical table
version or control-plane resource representing that version.

### Catalog-backed TableSnapshot example

On current `master`, canonical targets select the ORM execution path even
with an explicit handler and `persist="skip"`. A catalog-only `list` with
`target="list"` requires a database session, and a catalog-only `read` with
`target="read"` expects the ORM member identifier (`id` in this example).
Use `target="custom"` with the public aliases `list` and `read` to dispatch
directly to catalog handlers. The REST bindings still determine the methods
and paths, and the handlers use `table_id` and `snapshot_id` from the route.

The application supplies `app` and a `catalog` adapter. The resource uses a
plain class. `tx_scope="none"` and `persist="skip"` leave catalog I/O and
transaction ownership with the adapter.

```python
from tigrbl_core._spec import HttpRestBindingSpec, OpSpec, TableProfileSpec


def snapshot_profile(catalog):
    root = "/tables/{table_id}/snapshots"

    async def list_snapshots(ctx):
        return await catalog.list_snapshots(ctx["path_params"]["table_id"])

    async def read_snapshot(ctx):
        path = ctx["path_params"]
        return await catalog.get_snapshot(path["table_id"], path["snapshot_id"])

    async def rollback(ctx):
        path = ctx["path_params"]
        return await catalog.rollback_to_snapshot(
            path["table_id"],
            path["snapshot_id"],
            expected_head=ctx["payload"]["expected_head"],
        )

    async def expire(ctx):
        return await catalog.expire_snapshots(
            ctx["path_params"]["table_id"],
            dry_run=ctx["payload"].get("dry_run", True),
        )

    def op(alias, arity, method, suffix, handler):
        return OpSpec(
            alias=alias,
            target="custom",
            arity=arity,
            handler=handler,
            bindings=(HttpRestBindingSpec("http.rest", (method,), root + suffix),),
            tx_scope="none",
            persist="skip",
            expose_rpc=False,
        )

    return TableProfileSpec(
        kind="example.table_snapshot",
        custom=True,
        namespace="example",
        docs_exposure="declared",
        runtime_exposure="declared",
        ops=(
            op("list", "collection", "GET", "", list_snapshots),
            op("read", "member", "GET", "/{snapshot_id}", read_snapshot),
            op("rollback", "member", "POST", "/{snapshot_id}/_ops/rollback", rollback),
            op("expire", "collection", "POST", "/_ops/expire", expire),
        ),
    )


class TableSnapshot:
    TABLE_PROFILE = snapshot_profile(catalog)


app.include_table(TableSnapshot, prefix="")
```

The package implementation adds typed request and response schemas, operation
authorization, and capability checks before exposing rollback or expiration.

### Snapshot Reference Resource

Named snapshot references are a sibling resource. The collection exposes
`list_snapshot_refs` and `create_tag`, and the tag member exposes `drop_tag`.

```text
GET    /tables/{table_id}/snapshot-refs
POST   /tables/{table_id}/snapshot-refs/tags
DELETE /tables/{table_id}/snapshot-refs/tags/{tag_name}
```

## Proposed Validation Rules

- Reject a declared row mutation if its effective engine cannot satisfy the
  transaction scope. Require snapshot-read support for bindings that promise
  point-in-time queries.
- Require a concrete execution binding for each advertised lake operation.
  Keep scheduling metadata such as the blocking policy in `OpSpec.extra`
  while typed requirements enforce engine guarantees.
- Validate atomic metadata semantics for rollback and retention operations.
  Route bounded maintenance through request-response. Use a job handle for
  actions that outlive the request.
- Cover engine precedence, capability matching, and route and documentation
  exposure in the compiler and provider conformance tests.

## Scope and Open Questions

This document proposes contracts and an implementation sequence. A built-in
`LtapTable`, new canonical `TargetOp` values, concrete engine integrations,
SSOT acceptance, and release claims require follow-up work. Catalog credentials,
distributed locking and scheduling, format-specific optimization policies, and
automatic conversion of OLTP tables are outside this proposal.

- Should `as_of_snapshot` live in query schemas, `SessionSpec`, or a shared
  read-consistency spec? How should pagination carry the resolved selector?
- Should maintenance reuse a shared job status and cancellation surface?
- Must an LTAP profile expose both an OLTP and an OLAP op, or can an
  LTAP-capable engine back a deliberately narrower profile?
- Which lake actions should graduate to canonical targets after multiple
  adapters establish the same semantics?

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
