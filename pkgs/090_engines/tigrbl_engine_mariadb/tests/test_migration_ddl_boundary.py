"""Check the MariaDB backend's native DDL rollback boundary."""

import os
from uuid import uuid4

import pytest

from tigrbl_engine_mariadb.engine import mariadb_engine


def test_mariadb_permanent_ddl_commits_even_when_transaction_rolls_back():
    dsn = os.environ.get("TIGRBL_MIGRATIONS_TEST_MARIADB_DSN")
    if not dsn:
        pytest.skip("requires a disposable MariaDB database")

    engine, _ = mariadb_engine(dsn=dsn)
    table = f"tigrbl_migration_test_{uuid4().hex}"
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            connection.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql(f"INSERT INTO {table} VALUES (1)")
            transaction.rollback()

        with engine.connect() as connection:
            assert connection.exec_driver_sql(f"SELECT id FROM {table}").all() == []
    finally:
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
        finally:
            engine.dispose()
