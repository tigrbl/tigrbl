"""Writable publication catalog for otherwise immutable ROM sessions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_engine_sqlite import SQLiteMigrationProvider

from .engine import ROMEngine


@dataclass(frozen=True, slots=True)
class Publication:
    path: Path
    table: str

    @classmethod
    def from_mapping(cls, mapping) -> Publication | None:
        config = mapping or {}
        raw_path = config.get("publication_path")
        if raw_path is None:
            return None
        if not isinstance(raw_path, (str, Path)) or str(raw_path) in {"", ":memory:"}:
            raise ValueError("ROM publication_path must be a local file")
        if "://" in str(raw_path) or config.get("rows") is not None:
            raise ValueError(
                "ROM publication replaces embedded rows with a local catalog"
            )
        table = config.get("table")
        if (
            not isinstance(table, str)
            or not table
            or table.lower().startswith(("tigrbl_", "sqlite_"))
        ):
            raise ValueError("ROM publication requires an application table")
        return cls(Path(raw_path).resolve(), table)

    def provider(self) -> SQLiteMigrationProvider:
        return SQLiteMigrationProvider(self.path)


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


class PublishedROMEngine(ROMEngine):
    def __init__(self, publication: Publication, **kwargs) -> None:
        super().__init__(**kwargs)
        self.publication = publication

    def snapshot(self) -> ROMEngine:
        with self.publication.provider().inspect() as (connection, tables):
            if connection is None or self.publication.table not in tables:
                raise ValueError("ROM publication table is unavailable")
            table = _identifier(self.publication.table)
            key = _identifier(self.primary_key)
            cursor = connection.execute(f"SELECT * FROM {table} ORDER BY {key}")
            columns = tuple(item[0] for item in cursor.description)
            if self.primary_key not in columns:
                raise ValueError(
                    "ROM publication table is missing its declared primary key"
                )
            rows = [dict(zip(columns, row, strict=True)) for row in cursor]
        return ROMEngine(
            rows, primary_key=self.primary_key, namespace=self.namespace, spec=self.spec
        )

    async def _executeloop_impl(self, statements):
        return await self.snapshot()._executeloop_impl(statements)

    async def _executemany_impl(self, stmt, parameter_sets):
        return await self.snapshot()._executemany_impl(stmt, parameter_sets)

    def get(self, ident):
        return self.snapshot().get(ident)

    def scan(self):
        return self.snapshot().scan()


def capabilities(*, spec):
    try:
        publication = Publication.from_mapping(spec.mapping)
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


def provider(*, spec):
    publication = Publication.from_mapping(spec.mapping)
    if publication is None:
        raise ValueError("ROM migrations require a writable publication catalog")
    return publication.provider()
