import asyncio
import pytest
from sqlalchemy import delete
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_dataframe import register
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "migration_extra"
    id: Mapped[int] = mapped_column(primary_key=True)


def test_dataframe_versioned_catalog_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(
        {
            "kind": "dataframe",
            "publication_path": tmp_path / "catalog.sqlite",
        }
    )
    capabilities = spec.supports()["migrations"]
    assert capabilities["upgrade"] and capabilities["downgrade"]
    assert capabilities["rollback_on_failure"] and capabilities["transactional_ddl"]
    assert capabilities["transaction_mode"] == "versioned"
    assert not capabilities["online_backfill"] and not capabilities["cutover_barrier"]
    factory = None
    pinned = None

    def verify_snapshot(extra):
        nonlocal factory, pinned
        if factory is None and not extra:
            with pytest.raises(ValueError, match="no artifact"):
                spec.build()
            return
        if factory is None:
            _, factory = spec.build()
        session = factory()
        row = asyncio.run(session.get(Record, 1))
        if extra:
            assert row is not None and row.id == 1
            if pinned is None:
                pinned = session
        else:
            assert row is None
            assert asyncio.run(pinned.get(Record, 1)).id == 1
        session.apply_spec(EngineSessionSpec(read_only=False))
        with pytest.raises(RuntimeError, match="read-only"):
            session.add(Record(id=2))
        with pytest.raises(RuntimeError, match="read-only"):
            asyncio.run(session.execute(delete(Record)))

    assert_transactional_migration_lifecycle(
        spec.migration_provider(), verify_artifact=verify_snapshot
    )


def test_dataframe_embedded_tables_have_no_migration_provider():
    register()
    spec = EngineSpec.from_any({"kind": "dataframe", "tables": {}})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication_path"):
        spec.migration_provider()
