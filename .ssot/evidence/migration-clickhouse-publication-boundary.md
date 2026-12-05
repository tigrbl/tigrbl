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

The Keeper probe resolves the pointer in the test before constructing the
existing registry session. Its ledger is a marker table. A production opt-in
provider requires a registry-owned resolver, supported schema reconstruction,
the shared migration ledger and complete executor lifecycle, and retirement
that remains safe when an HTTP reader or in-flight query outlives its Keeper
session. The tested scope is one ClickHouse server with embedded Keeper.
No ClickHouse capability or inventory classification changes are supported by
this boundary evidence.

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
