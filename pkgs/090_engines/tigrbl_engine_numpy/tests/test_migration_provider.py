import asyncio

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_numpy import register
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


class Base(DeclarativeBase):
    pass


class Record(Base):
    __tablename__ = "migration_extra"
    id: Mapped[int] = mapped_column(primary_key=True)


def test_numpy_versioned_catalog_lifecycle(tmp_path):
    register()
    spec = EngineSpec.from_any(
        {
            "kind": "numpy",
            "publication_path": tmp_path / "catalog.sqlite",
            "table": "migration_extra",
        }
    )
    flags = spec.supports()["migrations"]
    assert flags["transaction_mode"] == "versioned"
    assert flags["upgrade"] and flags["downgrade"] and flags["rollback_on_failure"]
    assert flags["transactional_ddl"]
    assert not flags["online_backfill"] and not flags["cutover_barrier"]
    pinned = None
    factory = None

    def verify_snapshot(extra):
        nonlocal pinned, factory
        if not extra:
            read = factory or spec.build
            with pytest.raises(ValueError, match="no artifact"):
                read()
            if pinned is not None:
                assert pinned.to_records() == [{"id": 1}]
            return
        engine, new_factory = spec.build()
        if factory is None:
            factory = new_factory
        session = factory()
        assert engine.array.tolist() == [[1]]
        assert session.to_records() == [{"id": 1}]
        assert asyncio.run(session.get(Record, 1)).id == 1
        session.apply_spec(EngineSessionSpec(read_only=False))
        with pytest.raises(RuntimeError, match="read-only"):
            session.add(Record(id=2))
        with pytest.raises(RuntimeError, match="read-only"):
            asyncio.run(session.execute(delete(Record)))
        if pinned is None:
            pinned = session

    assert_transactional_migration_lifecycle(
        spec.migration_provider(), verify_artifact=verify_snapshot
    )


def test_numpy_direct_array_has_no_migration_provider():
    register()
    spec = EngineSpec.from_any({"kind": "numpy", "array": [[1]]})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication_path"):
        spec.migration_provider()
