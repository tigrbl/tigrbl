"""Versioned XLSX publication for application tables in a local catalog."""

import io
import re
from functools import partial
from itertools import chain

from openpyxl import Workbook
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
    return ArtifactMigrationProvider(path, f"xlsx:{pk}", partial(_render, pk=pk))


def _render(connection, *, pk):
    tables = [
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
        if not name.lower().startswith(("sqlite_", "tigrbl_"))
    ]
    if not tables:
        return None

    workbook = Workbook()
    workbook.remove(workbook.active)
    for table in tables:
        if len(table) > 31 or re.search(r"[\\/*?:\[\]]", table):
            raise ValueError(f"invalid XLSX sheet name: {table!r}")
        if table.casefold() in {name.casefold() for name in workbook.sheetnames}:
            raise ValueError(f"duplicate XLSX sheet name: {table!r}")
        sheet = workbook.create_sheet(table)
        columns, rows = table_rows(connection, table)
        if pk not in columns:
            raise ValueError(
                f"published sheet {table!r} lacks primary key column {pk!r}"
            )
        if len(columns) > 16_384:
            raise ValueError("XLSX publication exceeds the worksheet column limit")
        for row_number, row in enumerate(chain((columns,), rows), start=1):
            if row_number > 1_048_576:
                raise ValueError("XLSX publication exceeds the worksheet row limit")
            for column, value in enumerate(row, start=1):
                if isinstance(value, bytes):
                    raise ValueError("XLSX publication does not support BLOB values")
                if isinstance(value, str) and len(value) > 32_767:
                    raise ValueError("XLSX publication exceeds the cell text limit")
                cell = sheet.cell(row_number, column, value)
                if isinstance(value, str):
                    cell.data_type = "s"
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
