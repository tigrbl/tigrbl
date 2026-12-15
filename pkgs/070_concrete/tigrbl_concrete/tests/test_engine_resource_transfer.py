"""The provider owns transfer of its driver state, independently of the compiler."""

import pytest

from tigrbl_concrete._concrete._engine import EngineProvider
from tigrbl_core._spec import EngineSpec


def test_transfer_restores_data_and_schema_in_a_new_engine():
    spec = EngineSpec(name="transfer", kind="sqlite", memory=True, async_=False)
    source = EngineProvider(spec)
    target = EngineProvider(spec)
    engine, maker = source.ensure()
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("create table sample(n integer)")
            connection.exec_driver_sql("insert into sample values (42)")
            with pytest.raises(ValueError, match="idle"):
                source._snapshot_resources()
        payload = source._snapshot_resources()
        target._restore_resources(payload)
        restored, restored_maker = target.ensure()
        assert restored is not engine and restored_maker is not maker
        with restored.begin() as connection:
            assert connection.exec_driver_sql("select n from sample").scalar() == 42
            connection.exec_driver_sql("delete from sample")
        with engine.connect() as connection:
            assert connection.exec_driver_sql("select n from sample").scalar() == 42
        injected = EngineProvider(spec, engine, maker)
        with pytest.raises(ValueError, match="externally supplied"):
            injected._snapshot_resources()
    finally:
        engine.dispose()
        if target._engine is not None:
            target._engine.dispose()
