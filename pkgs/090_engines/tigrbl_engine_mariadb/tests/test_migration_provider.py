"""Forward-only DDL must leave evidence of failures that rollback cannot undo."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_mariadb import register
from tigrbl_migrations import (
    ExecutionError,
    Migration,
    MigrationError,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"kind": "mysql", "migration_mode": "forward_only"},
        {"async": True, "migration_mode": "forward_only"},
    ],
)
def test_forward_only_requires_explicit_synchronous_mariadb(options):
    register()
    spec = EngineSpec.from_any(
        {"kind": "mariadb", "dsn": "mysql+pymysql://localhost/test", **options}
    )
    assert not spec.supports()["migrations"]["upgrade"]
    with pytest.raises(ValueError, match="no migration provider"):
        spec.migration_provider()


@pytest.mark.parametrize("fail", [False, True])
def test_native_forward_only_execution(fail):
    dsn = os.getenv("TIGRBL_MIGRATIONS_TEST_MARIADB_DSN")
    if not dsn or os.getenv("TIGRBL_TEST_MARIADB_DISPOSABLE") != "1":
        pytest.skip("requires disposable MariaDB with database creation privileges")
    register()
    admin = create_engine(dsn)
    name = "migration_test_" + uuid4().hex
    with admin.begin() as db:
        db.exec_driver_sql(f"CREATE DATABASE {name}")
    try:
        url = make_url(dsn).set(database=name)
        spec = EngineSpec.from_any(
            {
                "kind": "mariadb",
                "migration_mode": "forward_only",
                "dsn": url.render_as_string(hide_password=False),
            }
        )
        provider = spec.migration_provider()
        manifest = StorageManifest(
            manifest_version="1.0.0",
            component_id="tigrbl.test.storage",
            distribution="test",
            import_root="test",
            schema_contract="1.0.0",
            migration_head="first",
            migrations_package="test.migrations",
        )

        def create(connection):
            connection.exec_driver_sql("CREATE TABLE records (id INTEGER PRIMARY KEY)")
            if fail:
                raise RuntimeError("after implicit commit")

        executor = MigrationExecutor(
            provider,
            StorageComposition.from_manifests(manifest),
            (Migration("first", manifest.component_id, upgrade=create),),
            {manifest.component_id: "1.0.0"},
        )
        with pytest.raises(MigrationError, match="acknowledgement"):
            executor.upgrade()
        with pytest.raises(MigrationError, match="downgrade"):
            executor.downgrade(executor.composition)
        with provider.inspect() as (_, tables):
            assert not tables
        if not fail:
            executor.upgrade(acknowledge_forward_only=True)
            assert executor.status() == {
                "applied_revisions": ["first"],
                "incomplete_executions": [],
            }
            assert not executor.upgrade(acknowledge_forward_only=True)[1].ordered
            return
        with pytest.raises(ExecutionError) as error:
            executor.upgrade(acknowledge_forward_only=True)
        assert str(error.value.__cause__) == "after implicit commit"
        with provider.inspect() as (_, tables):
            assert "records" in tables
        assert executor.status()["incomplete_executions"] == [
            {"execution_id": error.value.execution_id, "direction": "upgrade"}
        ]
        with pytest.raises(MigrationError, match="rollback"):
            executor.rollback(error.value.execution_id)
        with pytest.raises(ExecutionError) as retry:
            executor.upgrade(acknowledge_forward_only=True)
        assert "manual reconciliation" in str(retry.value.__cause__)
        assert retry.value.execution_id == error.value.execution_id
    finally:
        with admin.begin() as db:
            db.exec_driver_sql(f"DROP DATABASE {name}")
        admin.dispose()
