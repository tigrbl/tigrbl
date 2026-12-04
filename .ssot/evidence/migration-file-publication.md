# CSV and XLSX versioned migration verification

The candidate starts from master at 5a4c0a5b (PR #99). The targeted Python 3.12
suite completed with 91 passes and two expected failures in existing engine
RPC tests. PostgreSQL 16 and MariaDB 11.4 ran in disposable local containers.

CSV and XLSX were both exercised through their registered EngineSpec provider
and normal session factory. The lifecycle tests check upgrades, downgrades,
both failure directions, idempotent recovery, reapply, and schema, row,
ownership and revision agreement. They open sessions during the migration to
verify that uncommitted changes are invisible. A separate executor regression
injects a serialization error after the migration callback and verifies the
previous artifact bytes, schema, ledger and recovery.

CSV and XLSX use opt-in versioned publication backed by a local SQLite catalog.
Direct files continue to report migration DDL as unsupported. This brings
positive lifecycle coverage to seven packages and eight registrations.
Twenty-one packages remain pending. Their registration refusal tests and
the MariaDB DDL boundary test provide negative capability evidence.
