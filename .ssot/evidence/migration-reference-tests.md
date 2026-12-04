# Migration reference verification

Baseline: tigrbl master 2223456b, migration-lifecycle worktree.
Result: 52 passed, 3 existing tigrbl_typing deprecation warnings.

Test selection:
- pkgs/010_core/tigrbl_migrations/tests
- pkgs/010_core/tigrbl_core/tests/test_engine_spec.py
- pkgs/090_engines/tigrbl_engine_sqlite/tests/test_migration_provider.py
- pkgs/090_engines/tigrbl_engine_postgres/tests/test_migration_provider.py
- pkgs/210_tests/tigrbl_tests/tests/unit/test_cli_cmds.py
- pkgs/210_tests/tigrbl_tests/tests/unit/test_migration_startup.py

The PostgreSQL tests used a disposable PostgreSQL 16 container. SQLite tests
used private, file-backed temporary databases. The invocation included the
checkout package and package src paths on PYTHONPATH and the disposable
database DSN in TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN.

This proof covers the reference providers and opted-in backfill writers.
All-engine conformance and automatic Tigrbl runtime capture remain pending.

## Expanded provider reference suite

Result: 81 passed, with the same three existing Tigrbl typing deprecations.

The rerun added the DuckDB migration tests, both WAL migrations and smoke tests,
and the ROM package tests to the reference selection. PostgreSQL 16 used the
psycopg2 driver. PostgreSQL, SQLite, file-backed DuckDB, both WAL registrations,
and versioned ROM ran the same upgrade, downgrade, failure-recovery, and reapply
contract. ROM session tests verified that an in-flight session keeps its
previous committed snapshot through an upgrade and downgrade.

The provider inventory accounts for 28 distinct engine packages. Five have
reference tests, with six registrations covered. The remaining 23 packages
still require transactional migration support and provider conformance.
