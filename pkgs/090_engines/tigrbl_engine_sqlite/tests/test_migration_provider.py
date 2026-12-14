import pytest
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_sqlite.plugin import register


def test_capability_describes_the_configured_file_provider(tmp_path):
    register()
    filename = tmp_path / "storage.db"
    spec = EngineSpec.from_any({"kind": "sqlite", "path": str(filename)})
    assert spec.supports()["migrations"]["transactional_ddl"] is True
    with spec.migration_provider().transaction() as connection:
        connection.execute("CREATE TABLE reference (id INTEGER PRIMARY KEY)")
    with spec.migration_provider().transaction() as connection:
        assert connection.execute("SELECT * FROM reference").fetchall() == []

    memory = EngineSpec.from_any({"kind": "sqlite", "memory": True})
    assert memory.supports()["migrations"]["upgrade"] is False
    with pytest.raises(ValueError, match="file-backed"):
        memory.migration_provider()


def test_reference_migration_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(
        {"kind": "sqlite", "path": str(tmp_path / "migrations.db")}
    )
    assert_transactional_migration_lifecycle(spec.migration_provider())
