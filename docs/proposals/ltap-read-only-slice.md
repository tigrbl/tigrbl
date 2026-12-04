# LTAP read-only implementation plan

Baseline: [PR #99](https://github.com/tigrbl/tigrbl/pull/99), merge commit
`5a4c0a5b9fd4214275d1c724b4f1ae0ee4e18301`, and the
[LTAP table profile proposal](./ltap-table-profile.md). This is a draft plan
for the Tigrbl framework. Its acceptance and eventual release are independent
of Vanguard and Priv.

## First slice

Ship an opt-in, namespaced custom `LtapTable` profile, a catalog-backed
`TableSnapshot` resource, and one Apache Iceberg provider using PyIceberg.
Support historical row reads and lists on the data table, and snapshot listing
and lookup on the control plane. Use the catalog as the source of truth.

| Public operation | REST example | JSON-RPC method | Provider capability |
| --- | --- | --- | --- |
| `TableSnapshot.list` | `GET /tables/{table_id}/snapshots` | `TableSnapshot.list` | `ltap.list_snapshots` |
| `TableSnapshot.read` | `GET /tables/{table_id}/snapshots/{snapshot_id}` or `GET /tables/{table_id}/snapshots/_ops/current` | `TableSnapshot.read` | `ltap.get_snapshot` |
| `Order.read` | `GET /orders/{item_id}?as_of_snapshot=…` | `Order.read` | `ltap.read_at_snapshot` |
| `Order.list` | `GET /orders?as_of_snapshot=…` | `Order.list` | `ltap.list_at_snapshot` |

JSON-RPC takes named parameters equivalent to the REST path and query
parameters. Snapshot lookup without an ID resolves current head once. A table
with no commits has an empty history and no head. Missing explicit snapshots,
unknown tables and missing rows use the existing domain not-found outcome.
Data `read` and the first page of data `list` default to the current head
when the selector is omitted. An empty table yields an empty row list.

Use opaque string selectors on the wire, including for Iceberg's 64-bit IDs.
Scope identity to the authorized table's provider and catalog binding.
Return snapshot ID, UTC commit time, and nullable parent snapshot ID. If the
parent has expired, the ID can still describe lineage. Return the resolved
snapshot ID with data responses and a continuation cursor with paged results
when another page exists. The first slice selects one scalar, immutable,
non-null, unique row key per table and documents that guarantee. Restrict
queries to the operations and key/filter types the provider expressly supports.

## Framework integration

1. Add immutable, versioned `EngineOpCapability` and `EngineOpRequirement`
   types in `tigrbl_core._spec`. Match semantic IDs, exact validated SemVer
   strings and required guarantees. Add an empty-by-default
   `OpSpec.engine_requirements` tuple and preserve it through decorators,
   profile builders, serialization and compiler copies. Keep LTAP IDs and
   option types in the operation pack.
2. Add the typed `EngineSpec.capabilities()` accessor and optional structural
   registration hooks. The merged tree has capability helpers under
   `tigrbl_concrete.engine.capabilities`; the proposed core
   `_spec/capabilities.py` is absent even though the SQLite and PostgreSQL
   branches of `_storage_capabilities()` try to import it and fall through
   on failure. Add the core model and verify actual built-in and plugin
   outputs before relocating or delegating any helpers. Preserve legacy
   `supports()` keys, plugin extensions and migration capability behavior.
   Resolve the registration once on the typed path and leave engine/session
   construction out of discovery. Missing offers mean unsupported. Invalid
   offers, advertised capabilities with no handler, and provider discovery
   errors fail explicitly.
3. Reuse op → table → router → app engine precedence. Check requirements
   against the effective provider and configured table binding before
   REST, RPC or docs projection. An incompatible required LTAP binding fails
   application binding. An unsupported optional profile op is omitted from
   all projections. Bind capability and handler from the same registration.
   For the shared `TableSnapshot` resource, use a configured inventory of
   table bindings and expose it for eligible tables only. The authorized
   public table ID selects an inventory entry at runtime. Verify table
   identity and provider preconditions again when handling the request.
4. Add `pkgs/060_ops/tigrbl_ops_ltap` with provider protocol, schemas,
   operation factories and declarations. Model the opt-in profile after
   `TableProfileSpec` and use explicit `HttpRestBindingSpec` and
   `HttpJsonRpcBindingSpec` bindings. Keep the public aliases `list` and
   `read`. Use `target="custom"`, `tx_scope="none"` and
   `persist="skip"` for catalog-owned handlers. Canonical read/list targets
   currently select ORM execution even with a custom handler and persistence
   skipped. Use the same custom-target approach for the initial catalog data
   profile. Preserve existing OLTP and OLAP profiles and their query behavior.
   Confirm the explicit head and member bindings both reach the same operation
   and are represented accurately in OpenAPI and OpenRPC.
5. Add the optional Iceberg adapter under `pkgs/090_engines`. Register
   provider offers and execution together. The package owns table resolution,
   snapshot/metadata loading and scan execution. Use a PyIceberg SQL catalog
   backed by a temporary SQLite file and local Iceberg files in conformance
   tests. Load through PyIceberg and pin each data scan with
   `scan(snapshot_id=…)`. Bound blocking catalog/scan work and apply validated
   typed predicates and projections. Keep SDK dependencies in the adapter.
   [PyIceberg API](https://py.iceberg.apache.org/api/) ·
   [PyIceberg SQL catalog](https://py.iceberg.apache.org/reference/pyiceberg/catalog/sql/)

## Pagination and authorization

- **History pages.** Pin the catalog metadata revision from the first page.
  Enumerate retained snapshots from that immutable view, ordered by UTC
  commit time descending with the native snapshot ID as a deterministic
  tiebreaker. Resume by key within the same view. A mutable head, a
  timestamp-only cutoff, and numeric comparison against Iceberg snapshot IDs
  cannot define the history boundary. Reopen the exact metadata file with
  `StaticTable.from_metadata()` using a server-controlled reference, then
  verify its table UUID against the current authorized catalog binding.
  An unavailable revision returns a restart-required outcome.
  [PyIceberg StaticTable](https://py.iceberg.apache.org/reference/pyiceberg/table/#pyiceberg.table.StaticTable)
- **Data pages.** Resolve current or explicit snapshot once on the first
  request, then order by the configured row key and resume strictly after the
  last returned key on that snapshot. Apply policy and query filters before
  selecting the page. Iceberg scan order does not establish the API order.
  If PyIceberg cannot guarantee ordered pushdown, use bounded selection over
  the filtered batches and enforce a scan budget. A budget failure returns an
  explicit error before any partial page is returned. If the pin becomes
  unavailable, require a restart. An explicit selector that conflicts with a
  continuation is invalid.
- **Continuation contract.** Use expiring, opaque cursors bound to tenant,
  principal, operation, provider/catalog binding, immutable table identity,
  normalized query and page size, pin, and last key. Keep raw metadata paths
  and row keys private. Authenticate and authorize every request, including
  reuse of a valid cursor. Bind continuations to effective row/column policy
  state when applicable and invalidate them on policy changes. For external
  retention, check whether data pins remain addressable and fail closed when a
  pinned view cannot be honored. Commit-only stability is the first guarantee.
- **Operation authorization.** Declare protected, unique namespaced action IDs
  with `OperationSecurity` and the existing pre-transaction authorization
  path. Normalize the REST path/query and RPC named parameters to the same
  resource coordinates before the policy decision. Reuse existing table and
  tenant authorization. Require explicit history permission for metadata
  discovery, explicit historical reads and any data list that can issue a
  pinned continuation. Apply current row and column constraints to older
  snapshots. Check membership before catalog I/O and
  before revealing table or snapshot existence. Fail closed if the adapter
  cannot enforce the effective policy on the pinned schema. Keep provider
  internals and commit summaries out of public error and metadata payloads.

## Acceptance tests

| Check | Required evidence |
| --- | --- |
| Core compatibility | Existing SQLite, PostgreSQL and legacy plugins retain their capability behavior. Direct, decorated and profile-built requirements round-trip. Test version mismatch, malformed offers, missing handlers, all engine precedence levels, and required versus optional exposure. |
| Real history | Create an Iceberg table with multiple committed versions, including equal commit timestamps. Verify ordered list, exact lookup, nullable lineage, current head, empty history and an unavailable selector. Commit between history pages and prove concatenated results match the pinned first-page inventory exactly. |
| Real data | Verify historical member reads and pages after a writer using a separate catalog connection inserts, updates or deletes rows. Check membership and order across pages, no duplicates or gaps, latest unpinned reads, cursor replay, and expired/tampered/mismatched tokens. Include a same-name replacement table and schema-policy mismatch. |
| Authorization | Assert deny and missing-policy paths reach zero provider calls. Verify tenant isolation, metadata versus historical data permissions, policy revocation between pages, and row/column restrictions on an old snapshot. |
| Transport and docs | Drive both carriers through the normal app entry points against the same real adapter. Assert normalized request, action and domain outcome parity for success, invalid input, denied access, missing snapshot and unavailable continuation. Verify each transport's native envelope, path/parameter schemas, enabled method inventory and OpenAPI/OpenRPC projections. |
| Packaging | Run owning package tests and installed-package smoke with the optional provider, and confirm the base install works without it. Use the repo's SSOT CLI to register the implementation slice and link conformance tests and evidence when implementation starts. |

The planning probe used PyIceberg 0.12.0, SQLite metadata, local files, and
separate writer and reader catalog instances. It confirmed snapshot lookup,
reopening the original metadata revision with the original history, and
a pinned scan after an intervening commit. On Windows the probe
used a native warehouse path with FsspecFileIO after the file URI was rejected
by PyArrow. Tigrbl transport bindings, cursor implementation, schema policy,
and concurrent catalog behavior beyond the intervening commit still require
the integration tests above.

## Follow-up backlog

| Work | Acceptance starting point |
| --- | --- |
| Pinned analytical queries | Extend the same selector semantics to `aggregate` and `group_by`. Define bounded aggregation, projection and policy behavior. Assess snapshot resource count, exists and analytics separately. |
| Change reads | Define bounded `(from_snapshot, to_snapshot]` reads, distinguish per-commit and net modes, and bind cursors to endpoints and mode. Test history gaps. |
| Snapshot references and tags | Add list/create/drop, protective retention rules, reference identity and idempotency. |
| Rollback | Require atomic compare-and-set on `expected_head`, a retained eligible target, and conflict results for racing commits. |
| Retention | Provide dry-run and revalidate current head, protected references and active read guarantees at application time. Decide cleanup ownership and client behavior when history disappears. |
| Compaction | Preserve logical rows, define scopes and concurrent write guarantees, and expose status if work outlives the request. |
| Statistics | State what is refreshed and how it becomes visible to the planner. Prove scope and freshness with the provider. |
| Second adapter | Run shared provider conformance before considering canonical LTAP targets or default facade exposure. |

## Implementation notes

The opt-in packages are `tigrbl-ops-ltap` and `tigrbl-engine-iceberg`. The
service validates provider offers before constructing resources. Configuration
selects a provider per public table ID, either directly or through a
`RegisteredTableProvider` and `EngineSpec`. Automatic operation/table/router/
application engine inheritance and optional-profile projection remain follow-up
work. Existing automatic ORM provider resolution is independent of this
explicit catalog inventory.

The default cursor store is application-local. It keeps catalog metadata
locations and continuation keys server-side. Cursor expiry or eviction
requires the client to restart pagination.
