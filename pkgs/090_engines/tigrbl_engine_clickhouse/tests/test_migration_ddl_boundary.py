"""Native ClickHouse DDL and rollback boundaries."""

import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_clickhouse import register


@pytest.fixture
def clickhouse():
    port = os.environ.get("TIGRBL_TEST_CLICKHOUSE_PORT")
    if not port or os.environ.get("TIGRBL_TEST_CLICKHOUSE_DISPOSABLE") != "1":
        pytest.skip("requires an explicitly disposable loopback ClickHouse server")
    register()
    return {
        "kind": "clickhouse",
        "host": "127.0.0.1",
        "port": int(port),
        "username": os.environ.get("TIGRBL_TEST_CLICKHOUSE_USER", "default"),
        "password": os.environ.get("TIGRBL_TEST_CLICKHOUSE_PASSWORD", ""),
    }


@asynccontextmanager
async def registry_session(mapping, database="default"):
    spec = EngineSpec.from_any({**mapping, "database": database})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="no migration provider"):
        spec.migration_provider()
    _, factory = spec.build()
    session = factory()
    try:
        yield session
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_registry_rollback_keeps_cross_session_ddl_and_rows(clickhouse):
    name = f"tg_native_{uuid4().hex}"
    async with registry_session(clickhouse) as admin:
        await admin.execute(f"CREATE DATABASE {name} ENGINE = Atomic")
        try:
            async with (
                registry_session(clickhouse, name) as writer,
                registry_session(clickhouse, name) as reader,
            ):
                await writer.begin()
                assert writer.transaction_id is None
                await writer.execute(
                    "CREATE TABLE sample (id UInt64) ENGINE=MergeTree ORDER BY id"
                )
                await writer.execute("INSERT INTO sample VALUES (10)")
                assert await reader.execute("SELECT id FROM sample") == [(10,)]
                await writer.rollback()
                assert await reader.execute("SHOW TABLES") == [("sample",)]
                assert await reader.execute("SELECT id FROM sample") == [(10,)]
                await writer.begin()
                await writer.execute("DROP TABLE sample SYNC")
                await writer.rollback()
                assert await reader.execute("SHOW TABLES") == []
        finally:
            await admin.execute(f"DROP DATABASE {name} SYNC")


@pytest.mark.asyncio
async def test_experimental_server_transaction_rejects_ddl(clickhouse):
    async with registry_session(clickhouse) as session:
        session.client.command("BEGIN TRANSACTION")
        try:
            with pytest.raises(
                DatabaseError,
                match="Transactions are not supported for this type of query",
            ):
                await session.execute(
                    f"CREATE TABLE tg_exp_{uuid4().hex} (id UInt64) ENGINE=MergeTree ORDER BY id"
                )
        finally:
            session.client.command("ROLLBACK")


@pytest.mark.asyncio
async def test_multi_table_exchange_can_leave_schema_and_ledger_split(clickhouse):
    name = f"tg_exchange_{uuid4().hex}"
    async with registry_session(clickhouse) as admin:
        await admin.execute(f"CREATE DATABASE {name} ENGINE=Atomic")
        try:
            async with (
                registry_session(clickhouse, name) as writer,
                registry_session(clickhouse, name) as reader,
            ):
                await writer.execute("CREATE TABLE records (id UInt64) ENGINE=Memory")
                await writer.execute(
                    "CREATE TABLE staged_records (id UInt64, label String) ENGINE=Memory"
                )
                await writer.execute(
                    "CREATE TABLE migration_ledger (revision String) ENGINE=Memory"
                )
                await writer.execute("INSERT INTO records VALUES (1)")
                await writer.execute("INSERT INTO staged_records VALUES (2, 'next')")
                await writer.execute("INSERT INTO migration_ledger VALUES ('base')")

                with pytest.raises(DatabaseError, match="UNKNOWN_TABLE|does not exist"):
                    await writer.execute(
                        "EXCHANGE TABLES records AND staged_records, "
                        "migration_ledger AND missing_ledger"
                    )
                assert await reader.execute("SELECT * FROM records") == [(2, "next")]
                assert await reader.execute(
                    "SELECT revision FROM migration_ledger"
                ) == [("base",)]
        finally:
            await admin.execute(f"DROP DATABASE {name} SYNC")
