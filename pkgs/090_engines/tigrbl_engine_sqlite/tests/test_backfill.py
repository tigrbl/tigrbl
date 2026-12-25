from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
from tigrbl_engine_sqlite import SQLiteMigrationProvider
from tigrbl_migrations import (
    Backfill,
    MigrationError,
    activate,
    activate_group,
)


def scan(connection, cursor, limit):
    return connection.execute(
        "SELECT id, value FROM source WHERE id > ? ORDER BY id LIMIT ?",
        (cursor or "", limit),
    ).fetchall()


def project(connection, key, value):
    if value is None:
        connection.execute("DELETE FROM target WHERE id = ?", (key,))
    else:
        connection.execute(
            "INSERT INTO target VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def verify(connection):
    return all(
        not connection.execute(
            f"SELECT * FROM {left} EXCEPT SELECT * FROM {right}"
        ).fetchall()
        for left, right in (("source", "target"), ("target", "source"))
    )


@pytest.fixture
def backfill(tmp_path):
    provider = SQLiteMigrationProvider(tmp_path / "backfill.db")
    with provider.transaction() as connection:
        for table in ("source", "target"):
            connection.execute(
                f"CREATE TABLE {table} (id TEXT PRIMARY KEY, value TEXT)"
            )
        connection.executemany(
            "INSERT INTO source VALUES (?, ?)", [("a", "one"), ("b", "two")]
        )
    result = Backfill(provider, "source-to-target", scan, project)
    result.start(generation=1)
    return result


def test_resume_preserves_newer_writes_and_verifies_cutover(backfill):
    with pytest.raises(MigrationError, match="not eligible"):
        activate(backfill, generation=1, verify=verify)
    assert backfill.scan_batch(1) == 1
    with backfill.provider.transaction() as connection:
        connection.execute("DELETE FROM source WHERE id = 'a'")
        backfill.capture(connection, generation=1, key="a", value=None)
        connection.execute("UPDATE source SET value = 'newer' WHERE id = 'b'")
        backfill.capture(connection, generation=1, key="b", value="newer")

    resumed = replace(backfill)
    assert resumed.scan_batch(1) == 1
    assert resumed.scan_batch(1) == 0
    with pytest.raises(MigrationError, match="remain"):
        activate(resumed, generation=1, verify=verify)
    assert resumed.replay_batch(1) == 1
    assert resumed.replay_batch(1) == 1
    with pytest.raises(MigrationError, match="verification failed"):
        activate(resumed, generation=1, verify=lambda connection: False)
    receipt = activate(resumed, generation=1, verify=verify)
    assert receipt.generation == 2
    receipt.require_compatible({1, 2})
    with pytest.raises(MigrationError, match="active generation"):
        receipt.require_compatible({1})
    assert activate(resumed, generation=1, verify=verify) == receipt
    with (
        pytest.raises(MigrationError, match="no longer participates"),
        resumed.provider.transaction() as connection,
    ):
        connection.execute("INSERT INTO source VALUES ('stale', 'write')")
        resumed.capture(connection, generation=1, key="stale", value="write")
    with resumed.provider.transaction() as connection:
        assert verify(connection)
        assert connection.execute("SELECT * FROM target").fetchall() == [("b", "newer")]


def test_group_cutover_waits_for_every_checkpoint(backfill):
    other = Backfill(backfill.provider, "related", lambda *_: (), lambda *_: None)
    other.start(generation=1)
    assert backfill.scan_batch(8) == 2
    assert backfill.scan_batch(8) == 0
    group = (backfill, other)
    with pytest.raises(MigrationError, match="not eligible"):
        activate_group(group, generation=1, verify=verify)
    assert other.scan_batch(8) == 0
    with other.provider.transaction() as connection:
        other.capture(connection, generation=1, key="changed", value=None)
    with pytest.raises(MigrationError, match="remain"):
        activate_group(group, generation=1, verify=verify)
    assert other.replay_batch(8) == 1
    with pytest.raises(MigrationError, match="verification failed"):
        activate_group(group, generation=1, verify=lambda _: False)
    receipts = activate_group(group, generation=1, verify=verify)
    assert [(receipt.job_id, receipt.generation) for receipt in receipts] == [
        ("source-to-target", 2),
        ("related", 2),
    ]
    assert activate_group(group, generation=1, verify=verify) == receipts


def test_failed_batch_rolls_back_data_and_checkpoint(backfill):
    def fail(connection, key, value):
        project(connection, key, value)
        raise RuntimeError("worker stopped")

    with pytest.raises(RuntimeError, match="worker stopped"):
        replace(backfill, project=fail).scan_batch(1)
    with backfill.provider.transaction() as connection:
        assert connection.execute("SELECT * FROM target").fetchall() == []
    assert backfill.scan_batch(1) == 1
    with backfill.provider.transaction() as connection:
        assert connection.execute("SELECT * FROM target").fetchall() == [("a", "one")]


def test_capture_aborts_with_the_source_write(backfill):
    with (
        pytest.raises(RuntimeError, match="source operation failed"),
        backfill.provider.transaction() as connection,
    ):
        connection.execute("DELETE FROM source WHERE id = 'a'")
        backfill.capture(connection, generation=1, key="a", value=None)
        raise RuntimeError("source operation failed")
    assert backfill.replay_batch(10) == 0
    assert backfill.scan_batch(10) == 2
    assert backfill.scan_batch(10) == 0
    assert activate(backfill, generation=1, verify=verify).generation == 2


def test_cutover_waits_for_an_admitted_writer(backfill):
    assert backfill.scan_batch(10) == 2
    assert backfill.scan_batch(10) == 0
    started = Event()
    entered = Event()

    def verify_after_drain(connection):
        entered.set()
        return verify(connection)

    def attempt():
        started.set()
        return activate(backfill, generation=1, verify=verify_after_drain)

    with ThreadPoolExecutor(max_workers=1) as workers:
        with backfill.provider.transaction() as connection:
            connection.execute("DELETE FROM source WHERE id = 'a'")
            backfill.capture(connection, generation=1, key="a", value=None)
            pending = workers.submit(attempt)
            assert started.wait(5)
            assert not entered.wait(0.15)
        with pytest.raises(MigrationError, match="remain"):
            pending.result(timeout=5)

    assert backfill.replay_batch(10) == 1
    assert activate(backfill, generation=1, verify=verify_after_drain).generation == 2
