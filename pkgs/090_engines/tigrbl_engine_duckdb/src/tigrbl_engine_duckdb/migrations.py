"""Migration transactions for a local DuckDB catalog."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import duckdb
from filelock import FileLock
from tigrbl_concrete.engine.sql_provider import SQLMigrationProvider
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_migrations import LockError, MigrationError

from .duck_builder import _config, _duckdb_location, _is_quack_location

# Keep transaction control and external catalog effects outside migration callbacks.
_ALLOWED_STATEMENTS = {
    duckdb.StatementType.SELECT,
    duckdb.StatementType.INSERT,
    duckdb.StatementType.UPDATE,
    duckdb.StatementType.DELETE,
    duckdb.StatementType.MERGE_INTO,
    duckdb.StatementType.CREATE,
    duckdb.StatementType.ALTER,
    duckdb.StatementType.DROP,
}


class DuckDBMigrationConnection:
    def __init__(self, connection: duckdb.DuckDBPyConnection) -> None:
        self._connection = connection

    def execute(self, sql: str, parameters=None) -> DuckDBMigrationConnection:
        statements = self._connection.extract_statements(sql)
        if len(statements) != 1 or statements[0].type not in _ALLOWED_STATEMENTS:
            raise MigrationError(
                "DuckDB migrations require one transactional catalog statement"
            )
        # DuckDB classifies persistent secret creation as CREATE.
        if re.match(
            r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:PERSISTENT|TEMPORARY|TEMP)\s+)?SECRET\b",
            statements[0].query,
            re.IGNORECASE,
        ):
            raise MigrationError("DuckDB secrets are outside the migration transaction")
        if parameters is None:
            self._connection.execute(sql)
        else:
            self._connection.execute(sql, parameters)
        return self

    def fetchall(self) -> list[tuple]:
        return self._connection.fetchall()

    def fetchone(self) -> tuple | None:
        return self._connection.fetchone()


class DuckDBMigrationProvider(SQLMigrationProvider):
    """Serialize cooperative runners for one local file from plan through commit."""

    def __init__(self, path: Path, *, timeout: float = 10.0) -> None:
        self.path = path.resolve()
        self.timeout = timeout

    @contextmanager
    def _lock(self) -> Iterator[None]:
        from filelock import Timeout

        try:
            with FileLock(
                str(self.path) + ".tigrbl-migrations.lock", timeout=self.timeout
            ):
                yield
        except Timeout as error:
            raise LockError("DuckDB migration lock timed out") from error

    @contextmanager
    def transaction(self) -> Iterator[DuckDBMigrationConnection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock(), duckdb.connect(str(self.path)) as connection:
            connection.execute("BEGIN TRANSACTION")
            try:
                yield DuckDBMigrationConnection(connection)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    @contextmanager
    def inspect(
        self,
    ) -> Iterator[tuple[DuckDBMigrationConnection | None, Sequence[str]]]:
        if not self.path.is_file():
            yield None, ()
            return
        with self._lock(), duckdb.connect(str(self.path)) as connection:
            connection.execute("BEGIN TRANSACTION READ ONLY")
            try:
                rows = connection.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_catalog = current_database() AND table_schema = current_schema()"
                ).fetchall()
                yield (
                    DuckDBMigrationConnection(connection),
                    tuple(row[0] for row in rows),
                )
            finally:
                connection.rollback()


def _path(spec) -> Path | None:
    config = _config(spec.mapping, spec, spec.dsn)
    location = _duckdb_location(config)
    if (
        spec.async_
        or spec.memory
        or config.get("read_only")
        or location == ":memory:"
        or _is_quack_location(location)
        or "://" in location
    ):
        return None
    return Path(location)


def capabilities(*, spec):
    if _path(spec) is None:
        return MigrationCapabilities()
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="native",
    )


def provider(*, spec):
    path = _path(spec)
    if path is None:
        raise ValueError("migrations require a writable local DuckDB catalog")
    return DuckDBMigrationProvider(path)
