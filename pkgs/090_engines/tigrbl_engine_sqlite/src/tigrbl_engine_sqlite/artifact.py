"""Store the current serialized artifact in the same transaction as its ledger."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Connection
from typing import Any

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from ._migration_provider import SQLiteMigrationProvider


def publication_path(mapping: dict[str, Any]) -> Path | None:
    value = mapping.get("publication_path")
    if value is None:
        return None
    if (
        not isinstance(value, (str, Path))
        or str(value) in {"", ":memory:"}
        or "://" in str(value)
    ):
        raise ValueError("publication_path must be a local SQLite catalog file")
    if mapping.get("path") is not None or mapping.get("file") is not None:
        raise ValueError(
            "publication_path and direct file paths are mutually exclusive"
        )
    return Path(value).resolve()


def table_rows(connection: Connection, table: str):
    identifier = '"' + table.replace('"', '""') + '"'
    cursor = connection.execute(f"SELECT * FROM {identifier}")
    return tuple(column[0] for column in cursor.description), cursor


def _revisions(connection: Connection):
    if (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'tigrbl_schema_migrations'"
        ).fetchone()
        is None
    ):
        return []
    return connection.execute(
        "SELECT component_id, revision, execution_id FROM tigrbl_schema_migrations "
        "ORDER BY component_id, revision"
    ).fetchall()


class ArtifactMigrationProvider(SQLiteMigrationProvider):
    """Publish complete file snapshots under the SQLite migration writer lock."""

    capabilities = MigrationCapabilities.atomic("versioned")

    def __init__(
        self, path: Path, coordinate: str, render: Callable[[Connection], bytes | None]
    ) -> None:
        super().__init__(path, wal=True)
        self.coordinate = coordinate
        self.render = render

    def _content(self, connection: Connection) -> bytes | None:
        row = connection.execute(
            "SELECT coordinate, content FROM tigrbl_artifact_publication WHERE id = 1"
        ).fetchone()
        if row is None:
            return None
        coordinate, content = row
        self._check_coordinate(coordinate)
        return content

    def _check_coordinate(self, coordinate: str) -> None:
        if coordinate != self.coordinate:
            raise ValueError(
                "publication catalog belongs to a different engine configuration"
            )

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with super().transaction() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS tigrbl_artifact_publication ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), coordinate TEXT NOT NULL, content BLOB)"
            )
            connection.execute(
                "INSERT INTO tigrbl_artifact_publication VALUES (1, ?, NULL) "
                "ON CONFLICT(id) DO NOTHING",
                (self.coordinate,),
            )
            (coordinate,) = connection.execute(
                "SELECT coordinate FROM tigrbl_artifact_publication WHERE id = 1"
            ).fetchone()
            self._check_coordinate(coordinate)
            before = _revisions(connection)
            yield connection
            if _revisions(connection) != before:
                connection.execute(
                    "UPDATE tigrbl_artifact_publication SET content = ? WHERE id = 1",
                    (self.render(connection),),
                )

    def read_artifact(self) -> bytes:
        with self.inspect() as (connection, tables):
            if connection is not None and "tigrbl_artifact_publication" in tables:
                content = self._content(connection)
                if content is not None:
                    return content
        raise ValueError("no artifact is currently published")
