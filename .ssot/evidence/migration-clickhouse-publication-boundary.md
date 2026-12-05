# ClickHouse migration publication boundary

The ClickHouse package and pending-engine inventory selection passed 27 tests
on disposable ClickHouse 25.8.33.6 with embedded Keeper and Kazoo 2.10.0.
The normal registry built all ClickHouse sessions used by the tests.

- A second session saw a MergeTree table and its inserted row before and after
  the first session called Tigrbl rollback. A dropped table stayed dropped
  after rollback. The registry exposes no migration provider.
- With the server's experimental transactions enabled, an explicit
  `BEGIN TRANSACTION` succeeded and ClickHouse rejected `CREATE TABLE` with
  code 48 before rollback.
- A single multi-table `EXCHANGE` call applied its first swap and failed on a
  missing table in the second swap. The independent reader saw the new record
  shape and row alongside the previous ledger marker.
- A version-checked Keeper transaction switched the one authoritative
  generation pointer. Independent Tigrbl readers resolved old and new
  schemas, rows, and probe ledger markers together. Closing the former
  writer's Keeper session before publication preserved the previous
  generation. The next acquisition advanced the fence, and a stale writer
  received `BadVersionError`. After an injected lost acknowledgment, an
  independent Keeper client found the committed generation.
- An ephemeral reader pin blocked retirement. Closing the Keeper session
  released the pin while the ClickHouse HTTP session could still read.
  Cleanup then retired and dropped that generation, and the HTTP reader
  failed on its next query. The durable retirement marker was visible to a
  separate Keeper session, and the repeated drop was idempotent.

## Registry-owned reader follow-up

The opt-in registry factory resolves the head and atomically acquires its
ephemeral reader pin. Each read checks that pin and creates a persistent
operation marker in a single Keeper transaction before issuing SQL. It
releases the marker on a confirmed result and retains it when completion
or release is uncertain. The public reader accepts read-query strings and
uses a read-only ClickHouse client.

A live test observed an admitted query in ClickHouse system.processes,
closed its Keeper session, and verified that the operation marker still
blocked retirement. The in-flight query completed. A second session with
a server-side removed pin failed to authorize another read despite an
open Keeper connection. The direct provider and its rollback boundaries
remain covered separately.

The actual shared MigrationExecutor stops during ledger bootstrap before
running any migration. ClickHouse 25.8.33.6 returns error 62 on the
`UNIQUE` constraint in `tigrbl_schema_ownership`. The package regression
test runs that same bootstrap against a registry-built staging session.
ClickHouse also needs ownership enforcement equivalent to the constraint
before its shared upgrade, downgrade, rollback, and reapply can pass.

The fenced writer and retirement logic remain test probes. The package
reader exposes no reclamation API. Automatic retirement requires terminal
reconciliation for durable operation markers, including abandoned
requests, and an enforced scope for any cross-database query. Keeper pin
expiry and an absent process-list entry alone do not establish that an
admitted HTTP request has finished or cannot start.

For reproduction, use disposable loopback ClickHouse and Keeper, configure the
server's `zookeeper` endpoint and top-level `allow_experimental_transactions=1`,
and install Kazoo 2.10.0 alongside package test dependencies. Set
`TIGRBL_TEST_CLICKHOUSE_DISPOSABLE=1`, `TIGRBL_TEST_CLICKHOUSE_PORT`,
`TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT`, and the optional
`TIGRBL_TEST_CLICKHOUSE_USER` and `TIGRBL_TEST_CLICKHOUSE_PASSWORD`.
Run the ClickHouse package tests together with
`tools/ci/tests/test_engine_migration_inventory.py` through the workspace
Python environment.

[ClickHouse transaction controls](https://clickhouse.com/docs/reference/statements/transactions) ·
[Multi-table EXCHANGE behavior](https://clickhouse.com/docs/reference/statements/exchange#exchange-multiple-tables) ·
[ClickHouse Keeper](https://clickhouse.com/docs/guides/oss/deployment-and-scaling/keeper)

## Constrained ledger and execution sequencing

A prototype provider stages the full SQLite migration ledger as an immutable
single-row ClickHouse table in the same generation as schema and records.
The provider applies migration callbacks to the ClickHouse staging database.
The SQLite ledger retains its actual primary keys and ownership UNIQUE
constraint. Both are sealed before the Keeper writer fence switches the
published generation.

The shared executor uses an optional transaction-scoped ledger factory. The
default SQL path is retained. Execution intent, result, and pending state
are stored through the ledger, and migration callbacks have an explicit
application connection. The ClickHouse adapter allows only one pending
execution per published generation. A failed duplicate physical ownership
claim leaves the current generation untouched. An abandoned intent blocks
the next execution and can be reconciled idempotently even if the caller
loses the rollback publication acknowledgment.

Against disposable ClickHouse 25.8.33.6 with embedded Keeper, the prototype
passed the shared upgrade, downgrade, failed upgrade, failed downgrade,
recovery, and reapply lifecycle. A normal registry reader saw the data
and the constrained ledger image selected by the same pin. The reference
regression selection covers the core suite and SQLite, DuckDB, CSV, XLSX,
and ROM. The native PostgreSQL reference tests ran separately on disposable
PostgreSQL 16.14.

An operation whose HTTP result was confirmed before Keeper release failed
can be reconciled through a fresh Keeper session while the originating
process still has that confirmation. The regression proves that a marker
with an unknown outcome still prevents retirement. Automatic cleanup
requires durable, server-verifiable terminal evidence for the exact
admitted query and protection against retries or requests that have yet to
start. It also requires enforced generation scope for cross-database reads.
The prototype covers its test table shapes. A production provider still
needs fail-closed schema reconstruction and publication of the supported
ClickHouse catalog subset. The registry keeps migration capability
unsupported and automated retirement disabled.

## Canonical schema and generation-scoped read slice

The next local slice preflights all ordinary source tables in a disposable
Atomic database before creating any staged table. The supported grammar
covers local MergeTree tables with UInt64 and String columns, literal
defaults, a simple ordering column and the standard index granularity.
It compares canonical source and clone definitions before copying rows
with synchronous inserts. An external view and an expression default
both failed before the staging database acquired any tables. The current
Keeper head and an unknown operation marker survived both rejections.

The scoped reader option binds the configured ClickHouse account to the
expected generation and checks for exactly that database's SELECT grant.
The live test used a separate account for each generation. Native
ClickHouse permissions denied qualified reads in both directions, including
a read through a CTE. A broader account and a new session using stale
generation credentials both failed closed. The old pinned reader kept its
old rows while the new reader saw the canonical clone, copied rows, and
a default applied to a new row. The unknown operation marker continued
to block retirement after the old session closed.

This slice assumes trusted, immutable source tables during cloning and
database grants for the lifetime of each scoped account. It covers a
restricted application schema. Wider catalog reconstruction, production
credential provisioning and durable terminal evidence for unknown
operations remain explicit prerequisites for enabling migration support
or automated retirement.

## Durable observations for unknown operations

The next local probe records a persistent admission before sending the SQL
request. It binds the operation marker to a query ID, generation, SQL
digest, and database account. A separate observer queries the same
ClickHouse server for a matching initial QueryFinish after the original
HTTP connection and Keeper reader session have closed. It verifies the
database, user, and digest before using a version-checked Keeper update to
record the query-log host and finish timestamp. Another Keeper session can
read that evidence after the observer closes.

On disposable ClickHouse 25.8.33.6, the admitted query was visible in
system.processes before disconnect. The application did not consume an
HTTP result. The observer recorded the matching QueryFinish after
flushing the query log. An admission with no dispatched request and a
legacy marker without an admission identity both remained unknown.

After that durable observation, the same account successfully submitted the
same query and query ID a second time, over a separate connection.
ClickHouse logged another QueryFinish. The observer refused to issue
another receipt from the now ambiguous log history. The existing receipt
remained an observation of one attempt. The operation marker, unsent
admission, and legacy marker all continued to block retirement.

The probe uses a single disposable ClickHouse node and direct HTTP.
A production reclamation decision needs an enforceable replay fence across
every permitted dispatch and retry path. It also needs trusted query-log
coverage tied to the dispatched server and an attestation policy for
missing or ambiguous terminal events. Existing markers without a bound
dispatch identity cannot be adjudicated from the query log. The probe
provides no automatic marker deletion, generation cleanup, or migration
capability.

[ClickHouse query lifecycle events](https://clickhouse.com/blog/clickhouse-debugging-issues-with-system-tables)

## Single-dispatch crash proof

The experimental registry dispatch path enrolls the query ID, generation,
database user, SQL digest and ephemeral pin in a durable marker. The
dispatcher checks the pin and changes an unclaimed marker to a permanent
claim in one version-checked Keeper transaction. It sends a single direct
HTTP request only after that transaction succeeds. It keeps the claim
through transport exceptions and does not allow another worker to adopt it.
A retry from the reader receives a new admission and marker.

In the disposable deployment, the registry caller had no ClickHouse
password. A separate process held the generation-scoped ClickHouse
credential and authenticated to Keeper with a separate dispatch identity.
The operation marker gave the caller read access, and the generation
parent gave the caller create access without child delete access. In both
tests the caller was denied when it attempted to overwrite or delete the
claimed marker.

On ClickHouse 25.8.33.6 the test terminated the credential-holding process
after the Keeper claim and before SQL dispatch, and again in a separate
test after ClickHouse reported the admitted query in flight. A competing
process and replacements were denied the existing claim. The pre-send
case remained unknown. In the post-send case an independent observer
bound the QueryFinish record to the stored dispatch claim. A fresh
admission successfully returned rows in both tests. All claimed markers
continued to block generation retirement. The complete ClickHouse, core,
engine inventory, and reference selection passed 82 tests.

The proof covers the configured one-node ClickHouse topology, separated
Keeper permissions and a direct HTTP transport without automatic retries.
Deploying this contract requires routing every permitted generation read
through the credential holder, provisioning restrictive Keeper ACLs, and
keeping the ClickHouse account private. Legacy markers and any claim
without a bound terminal event remain unresolved. Automatic retirement
and ClickHouse migration capability remain disabled.
