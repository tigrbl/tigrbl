"""Migration provider for file-backed SQLite configurations."""

from sqlalchemy.engine import make_url
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from ._migration_provider import SQLiteMigrationProvider


def _database(spec):
    if spec.memory:
        return None
    if spec.dsn:
        url = make_url(spec.dsn)
        if url.query or url.get_backend_name() != "sqlite":
            return None
        database = url.database
    else:
        database = spec.path
    return database if database and database != ":memory:" else None


def capabilities(*, spec):
    if not _database(spec):
        return MigrationCapabilities()
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="native",
    )


def provider(*, spec):
    if not (database := _database(spec)):
        raise ValueError("migration execution requires file-backed SQLite")
    return SQLiteMigrationProvider(database)
