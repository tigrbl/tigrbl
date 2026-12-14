"""Versioned catalog snapshots shared by the pandas-backed engines."""

import json
from dataclasses import replace

import pandas as pd
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from tigrbl_migrations.artifact import (
    ArtifactMigrationProvider,
    publication_path,
    table_rows,
)
from tigrbl_migrations.publication.capabilities import versioned_capabilities


class FramePublication:
    def __init__(self, provider: ArtifactMigrationProvider, pks: dict[str, str]):
        self.provider = provider
        self.pks = pks

    @classmethod
    def from_mapping(cls, mapping):
        path = publication_path(mapping)
        if path is None:
            return None
        if mapping.get("tables") is not None:
            raise ValueError(
                "publication_path and embedded tables are mutually exclusive"
            )
        pks = mapping.get("pks", {})
        if not isinstance(pks, dict) or any(
            not isinstance(value, str) or not value
            for pair in pks.items()
            for value in pair
        ):
            raise ValueError(
                "pks must map application table names to primary key columns"
            )
        pks = dict(pks)

        def render(connection):
            tables = {}
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ):
                if name.lower().startswith(("sqlite_", "tigrbl_")):
                    continue
                columns, cursor = table_rows(connection, name)
                pk = pks.get(name, "id")
                if pk not in columns:
                    raise ValueError(
                        f"published table {name!r} lacks primary key column {pk!r}"
                    )
                rows = list(cursor)
                if any(isinstance(value, bytes) for row in rows for value in row):
                    raise ValueError(
                        "DataFrame publication does not support BLOB values"
                    )
                key_column = columns.index(pk)
                keys = [row[key_column] for row in rows]
                if None in keys or len(set(keys)) != len(keys):
                    raise ValueError(
                        f"published table {name!r} requires unique, non-null primary keys"
                    )
                tables[name] = [columns, rows]
            return json.dumps(tables, allow_nan=False).encode("utf-8")

        coordinate = json.dumps(["pandas-dataframe", pks], sort_keys=True)
        return cls(ArtifactMigrationProvider(path, coordinate, render), pks)

    def snapshot(self):
        tables = json.loads(self.provider.read_artifact())
        return {
            name: pd.DataFrame(rows, columns=columns, dtype=object)
            for name, (columns, rows) in tables.items()
        }


def migration_capabilities(*, spec):
    try:
        publication = FramePublication.from_mapping(spec.mapping or {})
    except ValueError:
        publication = None
    if publication is None:
        return MigrationCapabilities()
    return versioned_capabilities()


def migration_provider(*, spec):
    publication = FramePublication.from_mapping(spec.mapping or {})
    if publication is None:
        raise ValueError(f"{spec.kind} migrations require a local publication_path")
    return publication.provider


class ReadOnlyFrameSnapshot:
    """Keep publication sessions read-only even when callers change session policy."""

    def __init__(self, catalog):
        super().__init__(catalog, spec=EngineSessionSpec(read_only=True))

    def apply_spec(self, spec):
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    def _add_impl(self, obj):
        raise RuntimeError("write attempted in a read-only DataFrame publication")

    async def _delete_impl(self, obj):
        raise RuntimeError("write attempted in a read-only DataFrame publication")

    async def _execute_impl(self, stmt):
        if "delete" in type(stmt).__name__.lower():
            raise RuntimeError("write attempted in a read-only DataFrame publication")
        return await super()._execute_impl(stmt)


def build_reader(mapping, catalog_type, session_type):
    publication = FramePublication.from_mapping(mapping)

    class SnapshotSession(ReadOnlyFrameSnapshot, session_type):
        pass

    def load():
        return catalog_type(tables=publication.snapshot(), pks=dict(publication.pks))

    return load(), lambda: SnapshotSession(load())
