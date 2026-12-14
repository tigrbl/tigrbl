"""Versioned CSV publication for a single application table."""

import csv
import io
import json

from tigrbl_engine_sqlite.artifact import (
    ArtifactMigrationProvider,
    publication_path,
    table_rows,
)


def provider(mapping):
    path = publication_path(mapping)
    if path is None:
        return None
    pk = mapping.get("pk", "id")
    if not isinstance(pk, str) or not pk:
        raise ValueError("publication requires a non-empty primary key column name")
    table = mapping.get("table", "records")
    if (
        not isinstance(table, str)
        or not table
        or table.lower().startswith(("tigrbl_", "sqlite_"))
    ):
        raise ValueError("CSV publication requires an application table")

    def render(connection):
        if (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            is None
        ):
            return None
        columns, rows = table_rows(connection, table)
        if pk not in columns:
            raise ValueError(f"published CSV lacks primary key column {pk!r}")
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(columns)
        for row in rows:
            if any(isinstance(value, bytes) for value in row):
                raise ValueError("CSV publication does not support BLOB values")
            writer.writerow(row)
        return output.getvalue().encode("utf-8")

    return ArtifactMigrationProvider(path, json.dumps(["csv", table, pk]), render)
