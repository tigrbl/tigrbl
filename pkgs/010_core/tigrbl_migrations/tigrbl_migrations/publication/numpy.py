"""Versioned publication for NumPy's single application table."""

import json
from dataclasses import replace
from io import BytesIO

import numpy as np
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from tigrbl_migrations.artifact import (
    ArtifactMigrationProvider,
    publication_path,
    table_rows,
)
from tigrbl_migrations.publication.capabilities import versioned_capabilities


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
    return versioned_capabilities()


def migration_provider(*, spec):
    publication = NumpyPublication.from_mapping(spec.mapping or {})
    if publication is None:
        raise ValueError("numpy migrations require a local publication_path")
    return publication.provider


class _ReadOnlySnapshot:
    """Read-only session over one committed migration snapshot."""

    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.apply_spec(None)

    def apply_spec(self, spec: EngineSessionSpec | None) -> None:
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    def save(self, file=None, array=None, *, npz_key=None) -> None:
        raise RuntimeError("write attempted in a read-only NumPy publication")

    def _add_impl(self, obj):
        raise RuntimeError("write attempted in a read-only NumPy publication")

    async def _delete_impl(self, obj):
        raise RuntimeError("write attempted in a read-only NumPy publication")

    async def _tx_commit_impl(self) -> None:
        await self._flush_impl()
        await self._tx_rollback_impl()

    async def _execute_impl(self, stmt):
        if "delete" in type(stmt).__name__.lower():
            raise RuntimeError("write attempted in a read-only NumPy publication")
        return await super()._execute_impl(stmt)


def build_reader(mapping, engine_type, catalog_type, session_type, rows_from_array):
    publication = NumpyPublication.from_mapping(mapping)
    table = mapping.get("table", "records")
    pk = mapping.get("pk", "id")

    class SnapshotSession(_ReadOnlySnapshot, session_type):
        pass

    def load():
        columns, array = publication.snapshot()
        array.flags.writeable = False
        catalog = catalog_type(
            rows=rows_from_array(array, columns), columns=columns, pk=pk
        )
        return engine_type(
            array=array, table=table, pk=pk, columns=columns, catalog=catalog
        )

    return load(), lambda: SnapshotSession(load())
