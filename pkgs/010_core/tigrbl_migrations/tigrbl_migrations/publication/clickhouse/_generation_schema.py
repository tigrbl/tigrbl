"""Reconstruct the narrow, self-contained ClickHouse generation schema subset."""

from __future__ import annotations

import re


class UnsupportedGenerationSchema(ValueError):
    """The source or reconstructed schema falls outside the supported subset."""


_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_LITERAL = r"(?:[0-9]+|'[A-Za-z0-9 _-]*')"
_COLUMN = (
    rf"(?:{_IDENTIFIER}|`{_IDENTIFIER}`) (?:UInt64|String)(?: DEFAULT {_LITERAL})?"
)
_DEFINITION = re.compile(
    rf"\(\n    {_COLUMN}(?:,\n    {_COLUMN})*\n\)"
    rf"\nENGINE = MergeTree\nORDER BY {_IDENTIFIER}"
    r"(?:\nSETTINGS index_granularity = 8192)?"
)


def _identifier(name):
    if not re.fullmatch(_IDENTIFIER, name):
        raise UnsupportedGenerationSchema(f"Unsupported ClickHouse identifier {name!r}")
    return name


def _definition(client, database, table):
    name = f"{_identifier(database)}.{_identifier(table)}"
    [(ddl,)] = client.query(f"SHOW CREATE TABLE {name}").result_rows
    prefix, _, definition = ddl.partition("\n")
    if prefix != f"CREATE TABLE {name}" or not _DEFINITION.fullmatch(definition):
        raise UnsupportedGenerationSchema(
            f"Unsupported ClickHouse table definition for {name}"
        )
    return definition


def reconstruct_generation(client, source, target):
    """Copy ordinary local tables after preflighting the complete source catalog."""
    source, target = map(_identifier, (source, target))
    if source == target or client.query(f"SHOW TABLES FROM {target}").result_rows:
        raise UnsupportedGenerationSchema(
            "ClickHouse reconstruction requires an empty staging database"
        )

    engines = dict(
        client.query(
            "SELECT name, engine FROM system.databases "
            f"WHERE name IN ('{source}', '{target}')"
        ).result_rows
    )
    if engines != {source: "Atomic", target: "Atomic"}:
        raise UnsupportedGenerationSchema(
            "ClickHouse reconstruction requires Atomic databases"
        )

    names = client.query(f"SHOW TABLES FROM {source}").result_rows
    definitions = {name: _definition(client, source, name) for (name,) in names}
    for name, expected in definitions.items():
        client.command(f"CREATE TABLE {target}.{name} AS {source}.{name}")
        if _definition(client, target, name) != expected:
            raise UnsupportedGenerationSchema(
                f"ClickHouse reconstructed definition differs for {name}"
            )
        client.command(
            f"INSERT INTO {target}.{name} SELECT * FROM {source}.{name}",
            settings={"async_insert": 0},
        )
