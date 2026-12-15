from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_duckdb.duck_builder import duckdb_engine
from tigrbl_engine_duckdb.plugin import register
from tigrbl_migrations import MigrationError


def test_reference_migration_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(str(tmp_path / "migrations.duckdb"))
    assert spec.supports()["migrations"]["transactional_ddl"]
    assert_transactional_migration_lifecycle(spec.migration_provider())
    engine, _ = duckdb_engine(mapping=spec.mapping, spec=spec, dsn=spec.dsn)
    try:
        with engine.connect() as runtime:
            assert (
                runtime.exec_driver_sql("SELECT id FROM migration_extra").scalar() == 1
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "mapping",
    [
        {"path": ":memory:"},
        {"path": "catalog.duckdb", "read_only": True},
        {"dsn": "quack://example.test:9494"},
    ],
)
def test_unverified_duckdb_modes_remain_disabled(mapping):
    register()
    spec = EngineSpec.from_any({"kind": "duckdb", **mapping})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="writable local"):
        spec.migration_provider()


def test_catalog_writers_serialize_and_failed_ddl_is_invisible(tmp_path):
    register()
    spec = EngineSpec.from_any(str(tmp_path / "lock.duckdb"))
    first = spec.migration_provider()
    second = spec.migration_provider()
    waiting = Event()
    acquired = Event()

    def query_after_lock():
        waiting.set()
        with second.inspect() as (_, tables):
            acquired.set()
            return tables

    with ThreadPoolExecutor(max_workers=1) as workers:
        with pytest.raises(RuntimeError, match="injected"):
            with first.transaction() as connection:
                connection.execute("CREATE TABLE interrupted (id INTEGER)")
                result = workers.submit(query_after_lock)
                assert waiting.wait(5)
                assert not acquired.wait(0.15)
                raise RuntimeError("injected")
        assert "interrupted" not in result.result(timeout=10)


def test_callback_cannot_end_transaction(tmp_path):
    register()
    spec = EngineSpec.from_any(str(tmp_path / "callback.duckdb"))
    provider = spec.migration_provider()
    with pytest.raises(MigrationError, match="transactional catalog statement"):
        with provider.transaction() as connection:
            connection.execute("CREATE TABLE interrupted (id INTEGER)")
            connection.execute("COMMIT")
    with provider.inspect() as (_, tables):
        assert "interrupted" not in tables
