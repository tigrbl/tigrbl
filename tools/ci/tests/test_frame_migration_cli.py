import argparse
from dataclasses import replace
import json
import sys
from types import SimpleNamespace

import pytest

from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_dataframe import register as register_dataframe
from tigrbl_engine_numpy import register as register_numpy
from tigrbl_engine_pandas import register as register_pandas
from tigrbl_migrations import (
    DatabaseObject,
    Migration,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)
from tigrbl_migrations.cli import configure, execute


@pytest.mark.parametrize(
    "kind, register",
    [
        ("dataframe", register_dataframe),
        ("numpy", register_numpy),
        ("pandas", register_pandas),
    ],
)
def test_frame_cli_recovers_and_reapplies(
    kind, register, tmp_path, monkeypatch, capsys
):
    register()
    spec = EngineSpec.from_any(
        {
            "kind": kind,
            "table": "migration_extra",
            "publication_path": tmp_path / "catalog.sqlite",
        }
    )
    component = "test.frame.publication"
    manifest = StorageManifest(
        manifest_version="1.0.0",
        component_id=component,
        distribution="test",
        import_root="test",
        schema_contract="1.0.0",
        migration_head="one",
        migrations_package="test.migrations",
        objects=(DatabaseObject("table:migration_extra", "table", "migration_extra"),),
    )
    base = StorageComposition.from_manifests(manifest)
    head = StorageComposition.from_manifests(replace(manifest, migration_head="two"))
    fault = True

    def create(connection):
        connection.execute("CREATE TABLE migration_extra(id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO migration_extra VALUES (1)")

    def add_column(connection):
        connection.execute("ALTER TABLE migration_extra ADD COLUMN note")
        if fault:
            # The callback succeeds but serialization must reject this unsupported value.
            connection.execute("UPDATE migration_extra SET note = ?", (b"binary",))
        else:
            connection.execute("UPDATE migration_extra SET note = 'published'")

    def drop_column(connection):
        connection.execute("ALTER TABLE migration_extra DROP COLUMN note")

    first = Migration("one", component, upgrade=create)
    second = Migration(
        "two",
        component,
        parents=("one",),
        upgrade=add_column,
        reversible=True,
        downgrade=drop_column,
    )

    monkeypatch.setitem(
        sys.modules,
        "frame_migration_cli_fixture",
        SimpleNamespace(
            initial=lambda: MigrationExecutor(
                spec.migration_provider(), base, (first,), {component: "1.0.0"}
            ),
            executor=lambda: MigrationExecutor(
                spec.migration_provider(), head, (first, second), {component: "1.0.0"}
            ),
            base=base,
        ),
    )
    parser = argparse.ArgumentParser()
    configure(parser)

    def run(*command, factory="executor", exit_code=0):
        args = parser.parse_args(
            ["--executor", f"frame_migration_cli_fixture:{factory}", *command]
        )
        assert execute(args) == exit_code
        captured = capsys.readouterr()
        return json.loads(captured.out) if exit_code == 0 else captured.err

    def published():
        engine, sessions = spec.build()
        if kind == "numpy":
            return engine.columns, sessions().to_records()
        frame = engine.tables["migration_extra"]
        return list(frame.columns), frame.to_dict("records")

    run("upgrade", "--acknowledge-forward-only", factory="initial")
    assert published()[0] == ["id"]
    assert "failed" in run("upgrade", exit_code=1)
    status = run("status")
    assert status["applied_revisions"] == ["one"]
    assert published()[0] == ["id"]
    execution = status["incomplete_executions"][0]["execution_id"]
    assert run("rollback", "--execution", execution)["outcome"] == "rolled_back"
    fault = False
    assert run("upgrade")["revisions"] == ["two"]
    assert published()[1] == [{"id": 1, "note": "published"}]
    assert run("downgrade", "--to", "frame_migration_cli_fixture:base")[
        "revisions"
    ] == ["two"]
    assert published()[0] == ["id"]
    assert run("upgrade")["revisions"] == ["two"]
    assert run("status")["applied_revisions"] == ["one", "two"]
