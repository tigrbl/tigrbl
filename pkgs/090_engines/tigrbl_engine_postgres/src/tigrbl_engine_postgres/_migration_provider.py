"""PostgreSQL migration transactions sharing a database-local advisory lock."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Connection
from tigrbl_concrete.engine.sql_provider import SQLMigrationProvider

# Keep the existing provider key so capture and migration transactions contend.
_MIGRATION_LOCK = 0x54494752424C


def _transaction_is_provider_owned(_connection) -> None:
    raise RuntimeError("migration callbacks may not close the provider transaction")


class PostgresMigrationProvider(SQLMigrationProvider):
    def __init__(self, url, *, synchronous_commit: bool = False) -> None:
        self.engine = create_engine(url, isolation_level="READ COMMITTED")
        self.synchronous_commit = synchronous_commit

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
            if self.synchronous_commit:
                connection.exec_driver_sql("SET LOCAL synchronous_commit = 'on'")
            connection.exec_driver_sql(
                "SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,)
            )
            event.listen(connection, "commit", _transaction_is_provider_owned)
            event.listen(connection, "rollback", _transaction_is_provider_owned)
            try:
                yield connection
            finally:
                event.remove(connection, "commit", _transaction_is_provider_owned)
                event.remove(connection, "rollback", _transaction_is_provider_owned)

    @contextmanager
    def inspect(self) -> Iterator[tuple[Connection, Sequence[str]]]:
        with self.engine.begin() as connection:
            connection.exec_driver_sql(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            tables = connection.exec_driver_sql(
                "SELECT tablename FROM pg_tables WHERE schemaname = ANY(current_schemas(false))"
            )
            yield connection, tuple(row[0] for row in tables)
