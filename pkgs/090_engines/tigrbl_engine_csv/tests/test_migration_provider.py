import pytest
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_csv import register


def test_csv_publication_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(
        {
            "kind": "csv",
            "publication_path": tmp_path / "catalog.sqlite",
            "table": "migration_extra",
        }
    )
    assert spec.supports()["migrations"]["transaction_mode"] == "versioned"
    assert spec.supports()["migrations"]["transactional_ddl"]
    provider = spec.migration_provider()
    pinned = []

    def verify_artifact(extra):
        if not extra:
            with pytest.raises(ValueError, match="no artifact"):
                spec.build()
            return

        _, session_factory = spec.build()
        session = session_factory()
        assert session.table().to_dict("records") == [{"id": 1}]
        session.apply_spec(EngineSessionSpec(read_only=False))
        with pytest.raises(RuntimeError, match="read-only"):
            session.add(object())
        pinned.append(session)

    assert_transactional_migration_lifecycle(provider, verify_artifact=verify_artifact)
    assert pinned[0].table().to_dict("records") == [{"id": 1}]


def test_direct_csv_has_no_transactional_ddl():
    register()
    spec = EngineSpec.from_any({"kind": "csv", "path": "records.csv"})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication_path"):
        spec.migration_provider()
