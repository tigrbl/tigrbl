import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_postgres.plugin import register
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


def test_postgres_provider_uses_atomic_ddl_and_serializes_planning():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    engine = EngineSpec.from_any(dsn)
    assert engine.supports()["migrations"]["transactional_ddl"] is True
    provider = engine.migration_provider()
    name = "migration_test_" + uuid4().hex
    second_started = Event()
    second_acquired = Event()

    def read_after_lock():
        second_started.set()
        with provider.transaction() as connection:
            second_acquired.set()
            return connection.scalar(text("SELECT to_regclass(:name)"), {"name": name})

    try:
        with ThreadPoolExecutor(max_workers=1) as workers:
            with pytest.raises(RuntimeError, match="fail after writing"):
                with provider.transaction() as connection:
                    connection.exec_driver_sql(f"CREATE TABLE {name} (id integer)")
                    connection.exec_driver_sql(f"INSERT INTO {name} VALUES (1)")
                    second = workers.submit(read_after_lock)
                    assert second_started.wait(5)
                    assert not second_acquired.wait(0.15)
                    raise RuntimeError("fail after writing")
            assert second.result(timeout=5) is None
    finally:
        provider.engine.dispose()


def test_postgres_upgrade_downgrade_and_reapply():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    schema = "test_migration_" + uuid4().hex
    admin = create_engine(dsn)
    with admin.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {schema}")

    provider = None
    try:
        url = make_url(dsn).update_query_dict({"options": f"-csearch_path={schema}"})
        spec = EngineSpec.from_any(url.render_as_string(hide_password=False))
        provider = spec.migration_provider()
        assert_transactional_migration_lifecycle(provider)
    finally:
        if provider is not None:
            provider.engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()
