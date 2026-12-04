import os
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_postgres.plugin import register
from tigrbl_migrations import (
    DatabaseObject,
    Migration,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)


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

    def create_base(connection):
        connection.exec_driver_sql(
            "CREATE TABLE migration_base (id INTEGER PRIMARY KEY)"
        )

    def create_extra(connection):
        connection.exec_driver_sql(
            "CREATE TABLE migration_extra (id INTEGER PRIMARY KEY)"
        )
        connection.exec_driver_sql("INSERT INTO migration_extra VALUES (1)")

    def remove_extra(connection):
        connection.exec_driver_sql("DROP TABLE migration_extra")

    provider = None
    try:
        url = make_url(dsn).update_query_dict({"options": f"-csearch_path={schema}"})
        spec = EngineSpec.from_any(url.render_as_string(hide_password=False))
        provider = spec.migration_provider()
        component = "test.storage.postgres"
        base = StorageManifest(
            manifest_version="1.0.0",
            component_id=component,
            distribution="test-postgres",
            import_root="test_postgres",
            schema_contract="1.0.0",
            migration_head="base",
            migrations_package="test_postgres.migrations",
            objects=(
                DatabaseObject("table:migration_base", "table", "migration_base"),
            ),
        )
        head = replace(
            base,
            migration_head="head",
            objects=(
                *base.objects,
                DatabaseObject("table:migration_extra", "table", "migration_extra"),
            ),
        )
        executor = MigrationExecutor(
            provider,
            StorageComposition.from_manifests(head),
            (
                Migration("base", component, upgrade=create_base),
                Migration(
                    "head",
                    component,
                    parents=("base",),
                    upgrade=create_extra,
                    reversible=True,
                    downgrade=remove_extra,
                ),
            ),
            {component: "1.0.0"},
        )
        executor.upgrade(acknowledge_forward_only=True)
        execution, plan = executor.downgrade(StorageComposition.from_manifests(base))
        assert [migration.revision for migration in plan.ordered] == ["head"]
        assert executor.rollback(execution) == "committed"
        assert executor.status()["applied_revisions"] == ["base"]
        with provider.transaction() as connection:
            assert (
                connection.scalar(text("SELECT to_regclass('migration_extra')")) is None
            )
        assert len(executor.upgrade()[1].ordered) == 1
        with provider.transaction() as connection:
            assert connection.scalar(text("SELECT id FROM migration_extra")) == 1
    finally:
        if provider is not None:
            provider.engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()
