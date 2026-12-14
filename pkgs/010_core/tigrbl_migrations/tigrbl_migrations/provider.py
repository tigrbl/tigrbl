"""Engine contract for a serialized, atomic migration transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, Protocol

from .errors import LockError
from .ledger import MigrationLedger


class MigrationProvider(Protocol):
    def transaction(self) -> AbstractContextManager[Any]:
        """Acquire the migration lock before reading metadata and hold it through commit."""

    def inspect(self) -> AbstractContextManager[tuple[Any | None, Sequence[str]]]:
        """Return a read-only connection and its visible table names.

        Ledger adapters include logical migration metadata names when they
        store their records in a different physical representation.
        """


class MigrationLedgerProvider(MigrationProvider, Protocol):
    def ledger(self, connection: Any) -> MigrationLedger:
        """Return the ledger bound to the active provider transaction or inspection.

        The provider owns the ledger's lifetime and publishes it with the
        corresponding schema and data.
        """


def _ledger_for(provider: MigrationProvider, connection: Any) -> MigrationLedger:
    factory = getattr(provider, "ledger", None)
    return factory(connection) if callable(factory) else MigrationLedger(connection)


def _sqlite_migration_authorizer(action, _first, _second, _database, _trigger):
    if action in {
        sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_ATTACH,
        sqlite3.SQLITE_DETACH,
    }:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


class SQLiteMigrationProvider:
    """Reference provider using a dedicated SQLite writer transaction per execution."""

    def __init__(
        self, path: str | Path, *, timeout: float = 10.0, wal: bool = False
    ) -> None:
        self.path = path
        self.timeout = timeout
        self.wal = wal

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.path, timeout=self.timeout, isolation_level=None
        )
        try:
            if self.wal:
                (mode,) = connection.execute("PRAGMA journal_mode = WAL").fetchone()
                if mode != "wal":
                    raise LockError(
                        "SQLite could not enable WAL on the migration database"
                    )
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            connection.set_authorizer(_sqlite_migration_authorizer)
            try:
                yield connection
            finally:
                # Python 3.10 cannot clear the authorizer with None.
                connection.set_authorizer(lambda *_: sqlite3.SQLITE_OK)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def inspect(self) -> Iterator[tuple[sqlite3.Connection | None, Sequence[str]]]:
        path = Path(self.path).resolve()
        if not path.is_file():
            yield None, ()
            return
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            timeout=self.timeout,
            isolation_level=None,
        )
        try:
            connection.execute("BEGIN")
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
            yield connection, tuple(row[0] for row in tables)
        finally:
            connection.close()
