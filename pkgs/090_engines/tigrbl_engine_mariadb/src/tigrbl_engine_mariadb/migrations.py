"""Opt-in forward-only MariaDB DDL under a database-scoped advisory lock."""

from contextlib import contextmanager
from hashlib import sha256

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from tigrbl_concrete.engine.sql_provider import SQLMigrationProvider
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_migrations import LockError

from .engine import _mariadb_url


def configured_url(spec):
    mapping = spec.mapping or {}
    if (
        spec.kind != "mariadb"
        or spec.async_
        or mapping.get("migration_mode") != "forward_only"
    ):
        return None
    url = make_url(_mariadb_url(mapping, spec.dsn))
    if url.drivername not in {"mariadb+pymysql", "mysql+pymysql"} or not url.database:
        return None
    return url


class MariaDBMigrationProvider(SQLMigrationProvider):
    capabilities = MigrationCapabilities(
        upgrade=True,
        transaction_mode="forward_only",
        durable_ledger=True,
        execution_lock=True,
    )

    def __init__(self, url):
        # A dedicated connection releases GET_LOCK on close, even after implicit commits.
        self.engine = create_engine(url, poolclass=NullPool, hide_parameters=True)

    @contextmanager
    def transaction(self):
        with self.engine.begin() as connection:
            if not connection.dialect.is_mariadb:
                raise ValueError("forward-only execution requires a MariaDB server")
            database = connection.exec_driver_sql("SELECT DATABASE()").scalar_one()
            lock = sha256(("tigrbl.migrations:" + database).encode()).hexdigest()
            if (
                connection.exec_driver_sql(
                    "SELECT GET_LOCK(%s, 10)", (lock,)
                ).scalar_one()
                != 1
            ):
                raise LockError("MariaDB migration writer lock unavailable")
            yield connection

    @contextmanager
    def inspect(self):
        with self.engine.connect() as connection:
            connection.exec_driver_sql(
                "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"
            )
            tables = connection.exec_driver_sql(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()"
            )
            yield connection, tuple(row[0] for row in tables)
