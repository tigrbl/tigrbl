from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier

import pytest
from tigrbl_concrete.engine.sql_ledger import SQLMigrationLedger as MigrationLedger
from tigrbl_engine_sqlite import SQLiteMigrationProvider
from tigrbl_migrations import (
    DatabaseObject,
    ExecutionError,
    Migration,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)


def create_table(connection):
    connection.execute("CREATE TABLE base (id INTEGER PRIMARY KEY)")


def drop_table(connection):
    connection.execute("DROP TABLE base")


def storage():
    return StorageManifest(
        manifest_version="1.0.0",
        component_id="tigrbl.test.storage",
        distribution="test",
        import_root="test",
        schema_contract="1.0.0",
        migration_head="alpha-1",
        migrations_package="test.migrations",
        objects=(DatabaseObject("table:base", "table", "base"),),
    )


def create_extra(connection):
    connection.execute("CREATE TABLE extra (id INTEGER PRIMARY KEY)")
    connection.execute("INSERT INTO extra VALUES (1)")


def drop_extra(connection):
    connection.execute("DROP TABLE extra")


def fail_upgrade(connection):
    create_extra(connection)
    raise RuntimeError("upgrade interrupted")


def fail_downgrade(connection):
    drop_extra(connection)
    raise RuntimeError("downgrade interrupted")


def make_executor(provider, *, upgrade=create_extra, downgrade=drop_extra):
    initial = storage()
    component = initial.component_id
    extra = DatabaseObject("table:extra", "table", "extra")
    head = replace(initial, migration_head="alpha-2", objects=(*initial.objects, extra))
    executor = MigrationExecutor(
        provider,
        StorageComposition.from_manifests(head),
        (
            Migration(
                "alpha-1",
                component,
                upgrade=create_table,
                reversible=True,
                downgrade=drop_table,
            ),
            Migration(
                "alpha-2",
                component,
                parents=("alpha-1",),
                upgrade=upgrade,
                reversible=True,
                downgrade=downgrade,
            ),
        ),
        {component: "1.0.0"},
    )
    return executor, StorageComposition.from_manifests(initial)


def assert_state(provider, revisions, *, extra):
    with provider.transaction() as connection:
        ledger = MigrationLedger(connection)
        assert ledger.applied_revisions() == revisions
        count = connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'extra'"
        ).fetchone()[0]
        ownership = connection.execute(
            "SELECT count(*) FROM tigrbl_schema_ownership WHERE object_id = 'table:extra'"
        ).fetchone()[0]
        assert count == ownership == extra
        if extra:
            assert connection.execute("SELECT id FROM extra").fetchall() == [(1,)]


def test_upgrade_downgrade_and_reapply(tmp_path):
    provider = SQLiteMigrationProvider(tmp_path / "schema.db")
    executor, initial = make_executor(provider)
    first, upgrade = executor.upgrade()
    assert [step.revision for step in upgrade.ordered] == ["alpha-1", "alpha-2"]
    assert_state(provider, {"alpha-1", "alpha-2"}, extra=1)
    reverse, plan = executor.downgrade(initial)
    assert [step.revision for step in plan.ordered] == ["alpha-2"]
    assert_state(provider, {"alpha-1"}, extra=0)
    assert executor.rollback(reverse) == "committed"
    _, reapply = executor.upgrade()
    assert [step.revision for step in reapply.ordered] == ["alpha-2"]
    assert_state(provider, {"alpha-1", "alpha-2"}, extra=1)
    assert executor.rollback(first) == "committed"


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_failed_execution_leaves_data_and_schema_intact(tmp_path, direction):
    provider = SQLiteMigrationProvider(tmp_path / "schema.db")
    if direction == "upgrade":
        executor, _ = make_executor(provider, upgrade=fail_upgrade)
        action = executor.upgrade
        revisions, extra = set(), 0
    else:
        executor, target = make_executor(provider, downgrade=fail_downgrade)
        executor.upgrade()

        def action():
            return executor.downgrade(target)

        revisions, extra = {"alpha-1", "alpha-2"}, 1

    with pytest.raises(ExecutionError) as failure:
        action()
    assert isinstance(failure.value.__cause__, RuntimeError)
    assert_state(provider, revisions, extra=extra)
    assert executor.rollback(failure.value.execution_id) == "rolled_back"
    assert executor.rollback(failure.value.execution_id) == "rolled_back"


def test_concurrent_upgrades_run_each_revision_once(tmp_path):
    executor, _ = make_executor(SQLiteMigrationProvider(tmp_path / "schema.db"))
    barrier = Barrier(2)

    def start():
        barrier.wait(timeout=5)
        return len(executor.upgrade()[1].ordered)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(start) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [0, 2]


def test_lost_commit_acknowledgement_is_reconciled(tmp_path):
    backing = SQLiteMigrationProvider(tmp_path / "schema.db")

    class LostAcknowledgement:
        capabilities = backing.capabilities
        ledger = backing.ledger

        @contextmanager
        def transaction(self):
            with backing.transaction() as connection:
                yield connection
                committed = connection.execute(
                    "SELECT outcome FROM tigrbl_migration_executions"
                ).fetchone() == ("committed",)
            if committed:
                raise OSError("commit acknowledgement lost")

    executor, _ = make_executor(LostAcknowledgement())
    with pytest.raises(ExecutionError) as failure:
        executor.upgrade()
    assert_state(backing, {"alpha-1", "alpha-2"}, extra=1)
    assert (
        replace(executor, provider=backing).rollback(failure.value.execution_id)
        == "committed"
    )


def test_callback_cannot_commit_partial_schema(tmp_path):
    provider = SQLiteMigrationProvider(tmp_path / "schema.db")

    def invalid_upgrade(connection):
        create_extra(connection)
        connection.commit()

    executor, _ = make_executor(provider, upgrade=invalid_upgrade)
    with pytest.raises(ExecutionError) as failure:
        executor.upgrade()
    assert_state(provider, set(), extra=0)
    assert executor.rollback(failure.value.execution_id) == "rolled_back"


def test_migration_cli_uses_the_same_executor(tmp_path, monkeypatch, capsys):
    import argparse
    import json
    import sys
    from types import SimpleNamespace

    from tigrbl_migrations.cli import configure, execute

    executor, target = make_executor(SQLiteMigrationProvider(tmp_path / "schema.db"))
    monkeypatch.setitem(
        sys.modules,
        "migration_cli_fixture",
        SimpleNamespace(
            executor=lambda: executor,
            target=target,
        ),
    )
    parser = argparse.ArgumentParser()
    configure(parser)

    def run(*command):
        assert (
            execute(
                parser.parse_args(
                    ["--executor", "migration_cli_fixture:executor", *command]
                )
            )
            == 0
        )
        return json.loads(capsys.readouterr().out)

    assert run("upgrade", "--plan")["revisions"] == ["alpha-1", "alpha-2"]
    assert not (tmp_path / "schema.db").exists()
    assert run("upgrade")["revisions"] == ["alpha-1", "alpha-2"]
    assert run("downgrade", "--to", "migration_cli_fixture:target", "--plan")[
        "revisions"
    ] == ["alpha-2"]
    assert run("status")["applied_revisions"] == ["alpha-1", "alpha-2"]
    result = run("downgrade", "--to", "migration_cli_fixture:target")
    assert result["revisions"] == ["alpha-2"]
    assert (
        run("rollback", "--execution", result["execution_id"])["outcome"] == "committed"
    )
    assert run("status") == {
        "applied_revisions": ["alpha-1"],
        "incomplete_executions": [],
    }


def test_failed_artifact_render_restores_schema_ledger_and_published_bytes(tmp_path):
    from tigrbl_engine_sqlite.artifact import ArtifactMigrationProvider

    fail_render = False

    def render(connection):
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('base', 'extra') ORDER BY name"
        )
        content = ",".join(name for (name,) in tables).encode()
        if fail_render:
            raise ValueError("artifact serialization failed")
        return content

    provider = ArtifactMigrationProvider(
        tmp_path / "publication.sqlite", "test", render
    )
    executor, initial = make_executor(provider)
    executor.upgrade()
    before = provider.read_artifact()
    assert before == b"base,extra"

    fail_render = True
    with pytest.raises(ExecutionError) as failure:
        executor.downgrade(initial)
    assert str(failure.value.__cause__) == "artifact serialization failed"
    assert executor.rollback(failure.value.execution_id) == "rolled_back"
    assert provider.read_artifact() == before
    assert_state(provider, {"alpha-1", "alpha-2"}, extra=1)

    fail_render = False
    executor.downgrade(initial)
    assert provider.read_artifact() == b"base"
    executor.upgrade()
    assert provider.read_artifact() == before
