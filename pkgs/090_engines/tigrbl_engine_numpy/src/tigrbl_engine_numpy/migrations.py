"""Versioned publication for NumPy's single application table."""

from io import BytesIO
import json

import numpy as np

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_migrations.artifact import (
    ArtifactMigrationProvider,
    publication_path,
    table_rows,
)


class NumpyPublication:
    def __init__(self, provider: ArtifactMigrationProvider):
        self.provider = provider

    @classmethod
    def from_mapping(cls, mapping):
        path = publication_path(mapping)
        if path is None:
            return None
        conflicting = ("array", "load_path", "memmap_path", "columns", "npz_key")
        if any(mapping.get(key) is not None for key in conflicting):
            raise ValueError(
                "publication_path cannot be combined with direct NumPy inputs"
            )
        table = mapping.get("table", "records")
        pk = mapping.get("pk", "id")
        if (
            not isinstance(table, str)
            or not table
            or table.lower().startswith(("sqlite_", "tigrbl_"))
        ):
            raise ValueError("NumPy publication requires an application table")
        if not isinstance(pk, str) or not pk:
            raise ValueError("NumPy publication requires a primary key column")

        def render(connection):
            if (
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (table,),
                ).fetchone()
                is None
            ):
                return None
            columns, cursor = table_rows(connection, table)
            if pk not in columns:
                raise ValueError(
                    f"published table {table!r} lacks primary key column {pk!r}"
                )
            rows = list(cursor)
            key_column = columns.index(pk)
            keys = [row[key_column] for row in rows]
            if None in keys or len(set(keys)) != len(keys):
                raise ValueError(
                    "NumPy publication requires unique, non-null primary keys"
                )
            if any(isinstance(value, bytes) for row in rows for value in row):
                raise ValueError("NumPy publication does not support BLOB values")
            # The archive uses typed Unicode metadata; object arrays and pickle are never stored.
            serialized = [json.dumps(row, allow_nan=False) for row in rows]
            stream = BytesIO()
            np.savez(
                stream,
                columns=np.asarray(columns, dtype=str),
                rows=np.asarray(serialized, dtype=str),
            )
            return stream.getvalue()

        coordinate = json.dumps(["numpy", table, pk])
        return cls(ArtifactMigrationProvider(path, coordinate, render))

    def snapshot(self):
        with np.load(
            BytesIO(self.provider.read_artifact()), allow_pickle=False
        ) as archive:
            columns = archive["columns"].tolist()
            rows = [json.loads(row) for row in archive["rows"]]
        return columns, np.asarray(rows, dtype=object).reshape(-1, len(columns))


def migration_capabilities(*, spec):
    try:
        publication = NumpyPublication.from_mapping(spec.mapping or {})
    except ValueError:
        publication = None
    if publication is None:
        return MigrationCapabilities()
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="versioned",
    )


def migration_provider(*, spec):
    publication = NumpyPublication.from_mapping(spec.mapping or {})
    if publication is None:
        raise ValueError("numpy migrations require a local publication_path")
    return publication.provider
