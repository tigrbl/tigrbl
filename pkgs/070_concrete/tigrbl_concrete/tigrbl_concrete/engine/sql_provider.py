"""Shared persistence bindings for transactional SQL engine providers."""

from contextlib import contextmanager

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_migrations.errors import MigrationError

from .sql_backfill import SQLBackfillStore
from .sql_ledger import SQLMigrationLedger, _execute, _rows


class SQLMigrationProvider:
    """Subclasses supply engine-specific transaction and read-only inspect contexts."""

    capabilities = MigrationCapabilities.atomic()

    def ledger(self, connection):
        return SQLMigrationLedger(connection)

    @contextmanager
    def inspect_ledger(self):
        with self.inspect() as (connection, tables):
            if "tigrbl_schema_migrations" not in tables:
                yield None
            else:
                yield SQLMigrationLedger(
                    connection, has_executions="tigrbl_migration_executions" in tables
                )

    def backfill_store(self, connection, job_id):
        return SQLBackfillStore(connection, job_id)

    def active_generations(self, job_ids):
        with self.inspect() as (connection, tables):
            if "tigrbl_backfills" not in tables:
                raise MigrationError("cutover ledger is absent")
            active = {}
            for job_id in job_ids:
                rows = _rows(
                    _execute(
                        connection,
                        "SELECT generation FROM tigrbl_backfills WHERE job_id = ? AND phase = 'active'",
                        (job_id,),
                    )
                )
                if rows:
                    active[job_id] = rows[0][0]
            return active
