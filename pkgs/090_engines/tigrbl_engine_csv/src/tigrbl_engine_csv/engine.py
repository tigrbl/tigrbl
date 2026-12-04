from __future__ import annotations

from io import BytesIO
from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from tigrbl_engine_pandas.engine import DataFrameCatalog

from .migrations import provider
from .session import CsvSession


@dataclass
class CsvEngine:
    """Single-table CSV engine: one CSV file behaves like one table database."""

    path: str | None
    table: str
    pk: str
    catalog: DataFrameCatalog


def csv_engine(
    *, mapping: dict[str, Any] | None = None, **_: Any
) -> tuple[CsvEngine, Callable[[], CsvSession]]:
    """Build the ``csv`` engine handle and session factory for tigrbl."""
    config = dict(mapping or {})
    path = config.get("path") or config.get("file")
    publication = provider(config)
    if publication is None and (not isinstance(path, str) or not path):
        raise TypeError("mapping['path'] (or 'file') must be a non-empty string")

    table = config.get("table", "records")
    pk = config.get("pk", "id")
    read_csv_options = config.get("read_csv_options", {})

    if not isinstance(table, str) or not table:
        raise TypeError("mapping['table'] must be a non-empty string")
    if not isinstance(pk, str) or not pk:
        raise TypeError("mapping['pk'] must be a non-empty string")
    if not isinstance(read_csv_options, dict):
        raise TypeError("mapping['read_csv_options'] must be dict[str, Any]")

    def load() -> CsvEngine:
        source = BytesIO(publication.read_artifact()) if publication else path
        frame = pd.read_csv(source, **read_csv_options)
        if publication is not None and pk not in frame.columns:
            raise ValueError(f"published CSV lacks primary key column {pk!r}")
        catalog = DataFrameCatalog(tables={table: frame}, pks={table: pk})
        return CsvEngine(path=path, table=table, pk=pk, catalog=catalog)

    engine = load()

    def session_factory() -> CsvSession:
        return CsvSession(load() if publication else engine)

    return engine, session_factory


def csv_capabilities() -> dict[str, object]:
    return {
        "files": ["csv"],
        "single_table_database": True,
        "dataframe": True,
        "transactions": True,
        "dialect": "csv",
    }
