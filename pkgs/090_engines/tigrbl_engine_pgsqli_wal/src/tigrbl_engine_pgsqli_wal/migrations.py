"""Migration providers for the independent PostgreSQL and SQLite WAL engines."""

from sqlalchemy.engine import make_url
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_engine_postgres.migrations import PostgresMigrationProvider
from tigrbl_engine_sqlite import SQLiteMigrationProvider

from .engines.postgres_wal_engine import _pg_url

_NATIVE = MigrationCapabilities(
    upgrade=True,
    downgrade=True,
    rollback_on_failure=True,
    transactional_ddl=True,
    transaction_mode="native",
)


def _sqlite_database(spec):
    if spec.memory or spec.async_:
        return None
    if spec.dsn:
        url = make_url(spec.dsn)
        if url.drivername not in {"sqlite", "sqlite+pysqlite"} or url.query:
            return None
        path = url.database
    else:
        path = (spec.mapping or {}).get("path") or spec.path
    return path if path and path != ":memory:" else None


def _postgres_database(spec):
    if spec.async_ or not (spec.dsn or spec.mapping):
        return None
    url = make_url(_pg_url(spec.mapping, spec.dsn))
    if url.drivername == "postgresql":
        return url.set(drivername="postgresql+psycopg")
    return (
        url if url.drivername in {"postgresql+psycopg", "postgresql+psycopg2"} else None
    )


def sqlite_capabilities(*, spec):
    return _NATIVE if _sqlite_database(spec) else MigrationCapabilities()


def sqlite_provider(*, spec):
    if not (database := _sqlite_database(spec)):
        raise ValueError(
            "SQLite WAL migrations require a synchronous file-backed database"
        )
    return SQLiteMigrationProvider(database, wal=True)


def postgres_capabilities(*, spec):
    return _NATIVE if _postgres_database(spec) else MigrationCapabilities()


def postgres_provider(*, spec):
    if (url := _postgres_database(spec)) is None:
        raise ValueError("PostgreSQL WAL migrations require a synchronous driver")
    return PostgresMigrationProvider(url, synchronous_commit=True)
