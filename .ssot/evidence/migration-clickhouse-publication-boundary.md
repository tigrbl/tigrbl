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
