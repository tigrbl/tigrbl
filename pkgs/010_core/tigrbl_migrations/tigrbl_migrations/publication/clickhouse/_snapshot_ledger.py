"""Constrained ledger snapshots for staged ClickHouse generations."""

from __future__ import annotations

import sqlite3
from base64 import b64decode, b64encode
from binascii import Error as EncodingError
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from tigrbl_migrations.errors import LedgerError, LockError
from tigrbl_migrations.ledger import MigrationLedger

LEDGER_TABLE = "tigrbl_generation_ledger"


class ClickHouseGenerationLedger(MigrationLedger):
    """Use SQLite constraints while migration callbacks target ClickHouse."""

    def __init__(self, connection, stage):
        super().__init__(connection)
        self._stage = stage

    @property
    def migration_connection(self):
        return self._stage

    def begin_execution(self, execution_id, direction, initial_state):
        if self.pending_executions():
            raise LockError("a ClickHouse generation has a pending migration execution")
        super().begin_execution(execution_id, direction, initial_state)


@contextmanager
def open_generation_ledger(
    previous_reader, stage
) -> Iterator[ClickHouseGenerationLedger]:
    """Read an immutable prior image and stage a private, constrained copy."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "migration-ledger.sqlite3"
        if previous_reader is not None:
            rows = previous_reader.query(
                f"SELECT image FROM {LEDGER_TABLE} LIMIT 2"
            ).result_rows
            if len(rows) != 1:
                raise LedgerError(
                    "ClickHouse generation must contain exactly one migration ledger image"
                )
            try:
                contents = b64decode(rows[0][0], validate=True)
            except (EncodingError, ValueError) as error:
                raise LedgerError(
                    "ClickHouse generation contains an invalid migration ledger image"
                ) from error
            if not contents.startswith(b"SQLite format 3\x00"):
                raise LedgerError(
                    "ClickHouse generation contains an invalid migration ledger image"
                )
            path.write_bytes(contents)
        connection = sqlite3.connect(path)
        try:
            if previous_reader is not None and connection.execute(
                "PRAGMA integrity_check"
            ).fetchall() != [("ok",)]:
                raise LedgerError(
                    "ClickHouse generation migration ledger failed integrity check"
                )
            yield ClickHouseGenerationLedger(connection, stage)
        finally:
            connection.close()


def stage_generation_ledger(client, ledger: ClickHouseGenerationLedger) -> None:
    """Persist the entire ledger before the provider is allowed to switch the head."""
    ledger.connection.commit()
    (ledger_path,) = ledger.connection.execute(
        "SELECT file FROM pragma_database_list WHERE name = 'main'"
    ).fetchone()
    image = b64encode(Path(ledger_path).read_bytes()).decode("ascii")
    client.command(
        f"CREATE TABLE {LEDGER_TABLE} (image String) ENGINE=MergeTree ORDER BY tuple()"
    )
    client.insert(LEDGER_TABLE, [[image]], column_names=["image"])
