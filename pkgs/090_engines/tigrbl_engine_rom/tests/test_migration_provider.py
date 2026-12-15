from dataclasses import replace

import pytest
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_rom.plugin import build_rom, register
from tigrbl_migrations import (
    DatabaseObject,
    ExecutionError,
    Migration,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)


def test_versioned_rom_uses_shared_lifecycle(tmp_path):
    register()
    path = tmp_path / "publication.sqlite"
    config = {"kind": "rom", "publication_path": path, "table": "migration_extra"}
    spec = EngineSpec.from_any(config)
    assert spec.supports()["migrations"]["transaction_mode"] == "versioned"
    assert spec.supports()["migrations"]["transactional_ddl"]
    assert not spec.supports()["transactional"]
    assert_transactional_migration_lifecycle(spec.migration_provider())
    engine, session = build_rom(mapping=config)
    assert engine.get(1) == {"id": 1}
    assert session().get_row(1) == {"id": 1}


def test_embedded_rom_does_not_advertise_mutable_publication():
    register()
    spec = EngineSpec.from_any({"kind": "rom", "rows": [{"id": 1}]})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication catalog"):
        spec.migration_provider()


def test_rom_readers_pin_a_committed_schema_and_row_snapshot(tmp_path):
    register()
    config = {
        "kind": "rom",
        "publication_path": tmp_path / "publication.sqlite",
        "table": "records",
    }
    spec = EngineSpec.from_any(config)
    provider = spec.migration_provider()
    engine, session = build_rom(mapping=config)
    component = "test.storage.rom"
    base = StorageManifest(
        manifest_version="1.0.0",
        component_id=component,
        distribution="test-rom",
        import_root="test_rom",
        schema_contract="1.0.0",
        migration_head="rom-1",
        migrations_package="test_rom.migrations",
        objects=(DatabaseObject("table:records", "table", "records"),),
    )

    def create(connection):
        connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, title TEXT)")
        connection.execute("INSERT INTO records VALUES (1, 'legacy')")

    fault = True

    def add_version(connection):
        connection.execute("ALTER TABLE records ADD COLUMN version INTEGER")
        connection.execute("UPDATE records SET version = 2, title = 'published'")
        assert session().get_row(1) == {"id": 1, "title": "legacy"}
        if fault:
            raise RuntimeError("publication failed before commit")

    def remove_version(connection):
        connection.execute("ALTER TABLE records DROP COLUMN version")
        connection.execute("UPDATE records SET title = 'legacy'")

    first = Migration("rom-1", component, upgrade=create)
    second = Migration(
        "rom-2",
        component,
        parents=("rom-1",),
        upgrade=add_version,
        reversible=True,
        downgrade=remove_version,
    )
    legacy = StorageComposition.from_manifests(base)
    candidate = StorageComposition.from_manifests(replace(base, migration_head="rom-2"))
    versions = {component: "1.0.0"}
    MigrationExecutor(provider, legacy, (first,), versions).upgrade(
        acknowledge_forward_only=True
    )
    before = session()
    executor = MigrationExecutor(provider, candidate, (first, second), versions)
    with pytest.raises(ExecutionError) as captured:
        executor.upgrade()
    assert isinstance(captured.value.__cause__, RuntimeError)
    assert executor.rollback(captured.value.execution_id) == "rolled_back"
    assert engine.get(1) == before.get_row(1) == {"id": 1, "title": "legacy"}

    fault = False
    executor.upgrade()
    after = session()
    assert after.get_row(1) == {"id": 1, "title": "published", "version": 2}
    assert before.get_row(1) == {"id": 1, "title": "legacy"}
    executor.downgrade(legacy)
    assert session().get_row(1) == before.get_row(1)
    assert after.get_row(1) == {"id": 1, "title": "published", "version": 2}
