import os
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from tigrbl_concrete.engine.sql_testing import assert_transactional_migration_lifecycle
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_postgres.backfill import start_backfill_capture
from tigrbl_engine_postgres.backfill_snapshot import source_snapshot
from tigrbl_engine_postgres.plugin import register
from tigrbl_migrations import Backfill, MigrationError, activate


def test_postgres_provider_uses_atomic_ddl_and_serializes_planning():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    engine = EngineSpec.from_any(dsn)
    assert engine.supports()["migrations"]["transactional_ddl"] is True
    provider = engine.migration_provider()
    name = "migration_test_" + uuid4().hex
    second_started = Event()
    second_acquired = Event()

    def read_after_lock():
        second_started.set()
        with provider.transaction() as connection:
            second_acquired.set()
            return connection.scalar(text("SELECT to_regclass(:name)"), {"name": name})

    try:
        with ThreadPoolExecutor(max_workers=1) as workers:
            with pytest.raises(RuntimeError, match="fail after writing"):
                with provider.transaction() as connection:
                    connection.exec_driver_sql(f"CREATE TABLE {name} (id integer)")
                    connection.exec_driver_sql(f"INSERT INTO {name} VALUES (1)")
                    second = workers.submit(read_after_lock)
                    assert second_started.wait(5)
                    assert not second_acquired.wait(0.15)
                    raise RuntimeError("fail after writing")
            assert second.result(timeout=5) is None
    finally:
        provider.engine.dispose()


def test_postgres_upgrade_downgrade_and_reapply():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    schema = "test_migration_" + uuid4().hex
    admin = create_engine(dsn)
    with admin.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {schema}")

    provider = None
    try:
        url = make_url(dsn).update_query_dict({"options": f"-csearch_path={schema}"})
        spec = EngineSpec.from_any(url.render_as_string(hide_password=False))
        provider = spec.migration_provider()
        assert_transactional_migration_lifecycle(provider)
    finally:
        if provider is not None:
            provider.engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


def test_postgres_automatic_capture_resume_and_cutover():
    if not (dsn := os.getenv("TIGRBL_MIGRATIONS_TEST_POSTGRES_DSN")):
        pytest.skip("requires the disposable PostgreSQL test provider")
    register()
    schema = "test_capture_" + uuid4().hex
    admin = create_engine(dsn)
    with admin.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
    url = make_url(dsn).update_query_dict({"options": f"-csearch_path={schema}"})
    provider = EngineSpec.from_any(
        url.render_as_string(hide_password=False)
    ).migration_provider()
    writers = create_engine(url)

    def scan(connection, cursor, limit):
        rows = connection.execute(
            text(
                "SELECT id, revoked FROM source WHERE id > :cursor ORDER BY id LIMIT :limit"
            ),
            dict(cursor=cursor or "", limit=limit),
        )
        return [(key, {"revoked": revoked}) for key, revoked in rows]

    def project(connection, key, value):
        if value is None:
            connection.execute(text("DELETE FROM target WHERE id = :key"), {"key": key})
        else:
            connection.execute(
                text(
                    "INSERT INTO target VALUES (:key, :revoked) ON CONFLICT (id) "
                    "DO UPDATE SET revoked = excluded.revoked"
                ),
                dict(key=key, revoked=value["revoked"]),
            )

    def verify(connection):
        assert connection.exec_driver_sql("SELECT * FROM target ORDER BY id").all() == [
            ("a", True),
            ("d", False),
        ]
        assert connection.exec_driver_sql(
            "SELECT row_key, payload FROM tigrbl_backfill_changes ORDER BY row_key"
        ).all() == [
            ("a", '{"revoked": true}'),
            ("b", "null"),
            ("c", "null"),
            ("d", '{"revoked": false}'),
        ]
        return True

    try:
        with writers.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE source (id text PRIMARY KEY, revoked boolean NOT NULL, secret text)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE target (id text PRIMARY KEY, revoked boolean NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO source VALUES ('a', false, 'excluded'), ('b', false, 'excluded')"
            )
        options = dict(generation=1, table="source", key="id", columns=("revoked",))
        backfill = Backfill(provider, "membership", scan, project)
        with pytest.raises(ValueError, match="absent from the source"):
            start_backfill_capture(backfill, **{**options, "columns": ("absent",)})
        start_backfill_capture(backfill, **options)
        assert backfill.scan_batch(1) == 1
        with (
            pytest.raises(RuntimeError, match="abort writer"),
            writers.begin() as connection,
        ):
            connection.exec_driver_sql(
                "INSERT INTO source VALUES ('discarded', true, 'excluded')"
            )
            raise RuntimeError("abort writer")
        with writers.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE source SET revoked = true WHERE id = 'a'"
            )
            connection.exec_driver_sql("DELETE FROM source WHERE id = 'b'")
            connection.exec_driver_sql(
                "INSERT INTO source VALUES ('c', false, 'excluded')"
            )
            connection.exec_driver_sql("UPDATE source SET id = 'd' WHERE id = 'c'")
        with (
            pytest.raises(DBAPIError, match="cannot truncate"),
            writers.begin() as connection,
        ):
            connection.exec_driver_sql("TRUNCATE source")

        resumed = Backfill(provider, "membership", scan, project)
        start_backfill_capture(resumed, **options)
        assert resumed.scan_batch(8) == 1
        assert resumed.scan_batch(8) == 0
        with pytest.raises(MigrationError, match="remain"):
            activate(resumed, generation=1, verify=verify)
        assert resumed.replay_batch(2) == 2
        assert resumed.replay_batch(8) == 2

        holding_lock, finish = Event(), Event()
        writer_pid = Queue()

        def verify_under_lock(connection):
            holding_lock.set()
            assert finish.wait(5)
            return verify(connection)

        def legacy_write():
            with writers.begin() as connection:
                writer_pid.put(
                    connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                )
                connection.exec_driver_sql(
                    "UPDATE source SET revoked = false WHERE id = 'a'"
                )

        with ThreadPoolExecutor(max_workers=2) as workers:
            cutover = workers.submit(
                activate, resumed, generation=1, verify=verify_under_lock
            )
            try:
                assert holding_lock.wait(5)
                writer = workers.submit(legacy_write)
                pid = writer_pid.get(timeout=5)
                deadline = monotonic() + 3
                with writers.connect() as observer:
                    while not observer.execute(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}
                    ).scalar_one():
                        assert monotonic() < deadline, (
                            "legacy writer never waited for cutover"
                        )
                        sleep(0.02)
            finally:
                finish.set()
            receipt = cutover.result(timeout=5)
            assert receipt.generation == 2
            receipt.require_compatible({2})
            with pytest.raises(MigrationError, match="active generation"):
                receipt.require_compatible({1})
            with pytest.raises(DBAPIError, match="no longer writable"):
                writer.result(timeout=5)
        with writers.connect() as connection:
            assert verify(connection)
        with writers.begin() as connection:
            writer_role = connection.exec_driver_sql("SELECT session_user").scalar_one()
            connection.exec_driver_sql(
                "CREATE TABLE composite_source (tenant text, id text, revoked boolean, "
                "PRIMARY KEY (tenant, id))"
            )
        snapshot = source_snapshot(
            provider,
            job_id="composite",
            table="composite_source",
            key=("tenant", "id"),
            columns=("revoked",),
            generation=1,
            active_writer=writer_role,
        )
        assert snapshot.backfill.scan_batch(4) == 0
        with writers.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO composite_source VALUES ('first', 'member', true)"
            )
        assert snapshot.backfill.replay_batch(4) == 1
        assert (
            activate(snapshot.backfill, generation=1, verify=snapshot.verify).generation
            == 2
        )
    finally:
        writers.dispose()
        provider.engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()
