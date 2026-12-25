import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_pgsqli_wal import (
    build_postgres_wal_engine,
    build_sqlite_wal_engine,
    register,
)


def test_sqlite_wal_shared_migration_lifecycle(tmp_path):
    register()
    path = tmp_path / "migrations.db"
    spec = EngineSpec.from_any({"kind": "sqlite_wal", "path": str(path)})
    assert spec.supports()["migrations"]["transactional_ddl"]
    provider = spec.migration_provider()
    assert_transactional_migration_lifecycle(provider)
    with provider.inspect() as (connection, tables):
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert "migration_extra" in tables

    engine, _ = build_sqlite_wal_engine(mapping=spec.mapping, spec=spec)
    try:
        with engine.connect() as runtime:
            assert (
                runtime.exec_driver_sql("SELECT id FROM migration_extra").scalar() == 1
            )
    finally:
        engine.dispose()


def test_postgres_wal_shared_migration_lifecycle():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    schema = "test_migration_wal_" + uuid4().hex
    admin = create_engine(dsn)
    with admin.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
    provider = None
    try:
        url = make_url(dsn).update_query_dict({"options": f"-csearch_path={schema}"})
        spec = EngineSpec.from_any(
            {
                "kind": "postgres_wal",
                "dsn": url.render_as_string(hide_password=False),
            }
        )
        assert spec.supports()["migrations"]["transactional_ddl"]
        provider = spec.migration_provider()
        assert_transactional_migration_lifecycle(provider)
        with provider.transaction() as connection:
            assert (
                connection.exec_driver_sql("SHOW synchronous_commit").scalar() == "on"
            )
        engine, _ = build_postgres_wal_engine(
            mapping=spec.mapping, spec=spec, dsn=spec.dsn
        )
        try:
            with engine.connect() as runtime:
                assert (
                    runtime.exec_driver_sql("SELECT current_schema()").scalar()
                    == schema
                )
                assert (
                    runtime.exec_driver_sql("SELECT id FROM migration_extra").scalar()
                    == 1
                )
        finally:
            engine.dispose()
    finally:
        if provider is not None:
            provider.engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()
