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
