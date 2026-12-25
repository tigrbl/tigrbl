import pytest
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_xlsx import register


def test_xlsx_publication_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(
        {
            "kind": "xlsx",
            "publication_path": tmp_path / "catalog.sqlite",
        }
    )
    assert spec.supports()["migrations"]["transaction_mode"] == "versioned"
    assert spec.supports()["migrations"]["transactional_ddl"]
    provider = spec.migration_provider()
    pinned = []
    session_factory = None

    def verify_artifact(extra):
        nonlocal session_factory
        if not pinned and not extra:
            with pytest.raises(ValueError, match="no artifact"):
                spec.build()
            return
        if session_factory is None:
            _, session_factory = spec.build()
        session = session_factory()
        expected_sheets = ["migration_base"]
        if extra:
            expected_sheets.append("migration_extra")
            assert session.table("migration_extra") == [{"id": 1}]
            pinned.append(session)
        assert session.workbook().sheetnames == expected_sheets
        session.apply_spec(EngineSessionSpec(read_only=False))
        with pytest.raises(RuntimeError, match="read-only"):
            session.add(object())

    assert_transactional_migration_lifecycle(provider, verify_artifact=verify_artifact)
    assert pinned[0].table("migration_extra") == [{"id": 1}]


def test_direct_xlsx_has_no_transactional_ddl():
    register()
    spec = EngineSpec.from_any({"kind": "xlsx", "path": "records.xlsx"})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication_path"):
        spec.migration_provider()
