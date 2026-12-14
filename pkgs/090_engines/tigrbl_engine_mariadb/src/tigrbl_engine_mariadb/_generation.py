"""Reconstruct the supported MariaDB catalog subset into an empty generation."""

from dataclasses import dataclass
from itertools import groupby
import re


class UnsupportedCatalog(ValueError):
    """The generation cannot be reconstructed and validated faithfully."""


def _ident(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name):
        raise UnsupportedCatalog("catalog identifiers must be simple MariaDB names")
    return f"`{name}`"


def _qualified(schema, table):
    return f"{_ident(schema)}.{_ident(table)}"


@dataclass(frozen=True)
class _ForeignKey:
    table: str
    name: str
    parent: str
    column_pairs: tuple[tuple[str, str], ...]
    on_update: str
    on_delete: str

    def validate_rows(self, db, schema):
        present = " AND ".join(
            f"child.{_ident(child)} IS NOT NULL" for child, _ in self.column_pairs
        )
        matches = " AND ".join(
            f"parent.{_ident(parent)}=child.{_ident(child)}"
            for child, parent in self.column_pairs
        )
        if db.exec_driver_sql(
            f"SELECT 1 FROM {_qualified(schema, self.table)} AS child WHERE {present} "
            f"AND NOT EXISTS (SELECT 1 FROM {_qualified(schema, self.parent)} AS parent "
            f"WHERE {matches}) LIMIT 1"
        ).first():
            raise UnsupportedCatalog(
                "staged rows violate a generation-local foreign key"
            )

    def restore(self, db, target):
        child, parent = zip(*self.column_pairs, strict=True)
        child_sql = ", ".join(map(_ident, child))
        parent_sql = ", ".join(map(_ident, parent))
        db.exec_driver_sql(
            f"ALTER TABLE {_qualified(target, self.table)} ADD CONSTRAINT {_ident(self.name)} "
            f"FOREIGN KEY ({child_sql}) REFERENCES {_qualified(target, self.parent)} ({parent_sql}) "
            f"ON UPDATE {self.on_update} ON DELETE {self.on_delete}"
        )


def _foreign_keys(db, schema, tables):
    rows = db.exec_driver_sql(
        "SELECT k.TABLE_NAME, k.CONSTRAINT_NAME, k.REFERENCED_TABLE_SCHEMA, "
        "k.REFERENCED_TABLE_NAME, k.COLUMN_NAME, k.REFERENCED_COLUMN_NAME, "
        "r.UPDATE_RULE, r.DELETE_RULE "
        "FROM information_schema.KEY_COLUMN_USAGE k "
        "JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON "
        "r.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA AND r.CONSTRAINT_NAME=k.CONSTRAINT_NAME "
        "AND r.TABLE_NAME=k.TABLE_NAME "
        "WHERE k.TABLE_SCHEMA=%s AND k.REFERENCED_TABLE_NAME IS NOT NULL "
        "ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION",
        (schema,),
    ).all()
    result = []
    rules = {"RESTRICT", "NO ACTION", "CASCADE", "SET NULL"}
    for (table, name), group in groupby(rows, key=lambda row: (row[0], row[1])):
        items = list(group)
        _, _, parent_schema, parent, _, _, update, delete = items[0]
        if (
            any(row[2:4] != (schema, parent) for row in items)
            or parent_schema != schema
            or parent not in tables
            or update not in rules
            or delete not in rules
        ):
            raise UnsupportedCatalog("foreign keys must stay within the generation")
        columns = tuple((row[4], row[5]) for row in items)
        for identifier in (
            table,
            name,
            parent,
            *(item for pair in columns for item in pair),
        ):
            _ident(identifier)
        result.append(_ForeignKey(table, name, parent, columns, update, delete))
    return tuple(result)


def _inventory(db, schema):
    _ident(schema)
    for relation, column in (
        ("TRIGGERS", "TRIGGER_SCHEMA"),
        ("ROUTINES", "ROUTINE_SCHEMA"),
        ("EVENTS", "EVENT_SCHEMA"),
        ("PARTITIONS", "TABLE_SCHEMA"),
    ):
        extra = " AND PARTITION_NAME IS NOT NULL" if relation == "PARTITIONS" else ""
        if db.exec_driver_sql(
            f"SELECT 1 FROM information_schema.{relation} WHERE {column}=%s{extra} LIMIT 1",
            (schema,),
        ).first():
            raise UnsupportedCatalog(f"catalog contains unsupported {relation.lower()}")
    tables = {}
    for table, kind, engine, next_id in db.exec_driver_sql(
        "SELECT TABLE_NAME, TABLE_TYPE, ENGINE, AUTO_INCREMENT "
        "FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME",
        (schema,),
    ):
        if kind != "BASE TABLE" or engine != "InnoDB":
            raise UnsupportedCatalog("catalog requires ordinary InnoDB tables")
        _ident(table)
        tables[table] = next_id

    for kind in ("GENERATED", "INVISIBLE"):
        if db.exec_driver_sql(
            "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s "
            "AND LOCATE(%s, UPPER(EXTRA))>0 LIMIT 1",
            (schema, kind),
        ).first():
            raise UnsupportedCatalog(
                f"catalog contains unsupported {kind.lower()} columns"
            )
    return tables, _foreign_keys(db, schema, tables)


def _signature(db, schema, tables):
    return {
        table: db.exec_driver_sql(
            f"SHOW CREATE TABLE {_qualified(schema, table)}"
        ).one()[1]
        for table in tables
    }


def validate_generation(db, schema):
    """Reject catalog objects and cross-generation references outside the subset."""
    _, keys = _inventory(db, schema)
    for key in keys:
        key.validate_rows(db, schema)


def clone_generation(db, source, target):
    """Clone rows and verified signatures into a private, empty database.

    Callers hold the authority lock and keep both generations inaccessible to
    writers. Implicit DDL commits affect only the staged copy.
    """
    if source == target:
        raise UnsupportedCatalog("source and target must be different generations")
    current, keys = _inventory(db, source)
    staged, _ = _inventory(db, target)
    if staged:
        raise UnsupportedCatalog("target generation is not empty")
    if db.exec_driver_sql("SELECT @@foreign_key_checks").scalar_one() != 1:
        raise UnsupportedCatalog("cloning requires foreign-key enforcement")
    expected = _signature(db, source, current)
    for table, next_id in current.items():
        old, new = _qualified(source, table), _qualified(target, table)
        db.exec_driver_sql(f"CREATE TABLE {new} LIKE {old}")
        db.exec_driver_sql(f"INSERT INTO {new} SELECT * FROM {old}")
        if next_id is not None:
            db.exec_driver_sql(f"ALTER TABLE {new} AUTO_INCREMENT={int(next_id)}")
    for key in keys:
        key.restore(db, target)
    copied, copied_keys = _inventory(db, target)
    if (
        copied.keys() != current.keys()
        or copied_keys != keys
        or _signature(db, target, copied) != expected
    ):
        raise UnsupportedCatalog("cloned schema signature does not match the source")
