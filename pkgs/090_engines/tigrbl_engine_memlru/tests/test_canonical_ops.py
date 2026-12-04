from __future__ import annotations

import pytest
from sqlalchemy.orm.exc import NoResultFound

from tigrbl import Column, Schema, TableBase, build_schemas
from tigrbl.specs import F, IO, S
from tigrbl.types import JSON, Float, String
from tigrbl_core._spec import OpSpec
from tigrbl_ops_oltp import clear, count, create, delete, exists, list, read

from tigrbl_engine_memlru.lru import LRUCache
from tigrbl_engine_memlru.session import LRUSession


@pytest.fixture(scope="module")
def cache_entry():
    class CacheEntry(TableBase):
        __tablename__ = "memlru_canonical_entries"

        key = Column(
            storage=S(String, primary_key=True, nullable=False, autoincrement=False),
            field=F(py_type=str),
            io=IO(
                in_verbs=("create", "read", "delete"),
                out_verbs=("create", "read", "list"),
            ),
        )
        value = Column(
            storage=S(JSON, nullable=False),
            field=F(py_type=object),
            io=IO(in_verbs=("create",), out_verbs=("create", "read", "list")),
        )
        cost = Column(
            storage=S(Float, nullable=True),
            field=F(py_type=float),
            io=IO(in_verbs=("create",), out_verbs=("create", "read", "list")),
        )

    return CacheEntry


def test_public_schema_materializer_honors_column_io_directions(cache_entry) -> None:
    specs = tuple(
        OpSpec(alias=target, target=target)
        for target in ("create", "read", "delete", "clear")
    )

    build_schemas(cache_entry, specs)
    schemas = Schema.collect(cache_entry)

    assert set(schemas["create"]["in"].model_fields) == {"key", "value", "cost"}
    assert set(schemas["create"]["out"].model_fields) == {"key", "value", "cost"}
    assert set(schemas["read"]["in"].model_fields) == {"key"}
    assert set(schemas["read"]["out"].model_fields) == {"key", "value", "cost"}
    assert set(schemas["delete"]["in"].model_fields) == {"key"}
    assert set(schemas["delete"]["out"].model_fields) == {"deleted"}
    assert schemas["clear"]["in"].model_fields == {}
    assert set(schemas["clear"]["out"].model_fields) == {"deleted"}


@pytest.mark.asyncio
async def test_memlru_executes_canonical_record_operations(cache_entry) -> None:
    session = LRUSession(LRUCache(max_items=2))

    created = await create(
        cache_entry,
        {"key": "alpha", "value": {"score": 1}, "cost": 2.0},
        session,
    )
    assert created.key == "alpha"
    assert created.value == {"score": 1}

    fetched = await read(cache_entry, "alpha", session)
    assert fetched.key == "alpha"
    assert fetched.cost == 2.0
    assert (await exists(cache_entry, "alpha", session)) == {"exists": True}
    assert (await count(model=cache_entry, db=session)) == {"count": 1}
    assert [row.key for row in await list(model=cache_entry, db=session)] == [
        "alpha"
    ]

    assert await delete(cache_entry, "alpha", session) == {"deleted": 1}
    with pytest.raises(NoResultFound):
        await read(cache_entry, "alpha", session)


@pytest.mark.asyncio
async def test_memlru_clear_and_engine_session_contract(cache_entry) -> None:
    session = LRUSession(LRUCache(max_items=3))
    for key in ("alpha", "beta"):
        await create(cache_entry, {"key": key, "value": key}, session)

    assert (await session.get(cache_entry, "alpha")).value == "alpha"
    assert await clear(model=cache_entry, db=session) == {"deleted": 2}
    assert await session.get(cache_entry, "alpha") is None

    await session.close()
    with pytest.raises(RuntimeError, match="session is closed"):
        session.stats()
