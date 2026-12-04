"""Reusable conformance assertions for downstream storage packages."""

from __future__ import annotations

from typing import Iterable

from .composition import StorageComposition
from .manifests import StorageManifest, validate_unique_objects
from .migration import Migration


def assert_manifest_valid(manifest: StorageManifest) -> None:
    StorageManifest.from_mapping(manifest.canonical_mapping())


def assert_single_release_head(
    manifest: StorageManifest, migrations: Iterable[Migration]
) -> None:
    graph = StorageComposition.from_manifests(manifest).graph(migrations)
    graph.validate_release_head(
        component=manifest.component_id, declared_head=manifest.migration_head
    )


def assert_migration_graph_valid(
    composition: StorageComposition, migrations: Iterable[Migration]
) -> None:
    composition.graph(migrations).topological_order()


def assert_ownership_exclusive(composition: StorageComposition) -> None:
    validate_unique_objects(composition.manifests)


def assert_transactional_migration_lifecycle(provider, *, verify_artifact=None) -> None:
    """Run the same upgrade, downgrade and failure proof on an empty test catalog."""
    from dataclasses import replace

    from .errors import ExecutionError
    from .execution import MigrationExecutor
    from .ledger import _execute, _rows
    from .manifests import DatabaseObject

    fault: str | None = "upgrade"

    def create_base(connection):
        _execute(connection, "CREATE TABLE migration_base (id INTEGER PRIMARY KEY)")

    def create_extra(connection):
        _execute(connection, "CREATE TABLE migration_extra (id INTEGER PRIMARY KEY)")
        _execute(connection, "INSERT INTO migration_extra VALUES (1)")
        if verify_artifact is not None:
            verify_artifact(False)
        if fault == "upgrade":
            raise RuntimeError("injected upgrade failure")

    def remove_extra(connection):
        _execute(connection, "DROP TABLE migration_extra")
        if verify_artifact is not None:
            verify_artifact(True)
        if fault == "downgrade":
            raise RuntimeError("injected downgrade failure")

    component = "tigrbl.test.migration-conformance"
    base = StorageManifest(
        manifest_version="1.0.0",
        component_id=component,
        distribution="migration-conformance",
        import_root="migration_conformance",
        schema_contract="1.0.0",
        migration_head="base",
        migrations_package="migration_conformance.migrations",
        objects=(DatabaseObject("table:migration_base", "table", "migration_base"),),
    )
    head = replace(
        base,
        migration_head="head",
        objects=(
            *base.objects,
            DatabaseObject("table:migration_extra", "table", "migration_extra"),
        ),
    )
    executor = MigrationExecutor(
        provider,
        StorageComposition.from_manifests(head),
        (
            Migration("base", component, upgrade=create_base),
            Migration(
                "head",
                component,
                parents=("base",),
                upgrade=create_extra,
                reversible=True,
                downgrade=remove_extra,
            ),
        ),
        {component: "1.0.0"},
    )
    previous = StorageComposition.from_manifests(base)

    def verify(revisions: list[str], *, extra: bool) -> None:
        with provider.inspect() as (connection, tables):
            assert ("migration_base" in tables) == bool(revisions)
            assert ("migration_extra" in tables) == extra
            if extra:
                assert _rows(
                    _execute(connection, "SELECT id FROM migration_extra")
                ) == [(1,)]
            owners = _rows(
                _execute(
                    connection, "SELECT physical_name FROM tigrbl_schema_ownership"
                )
            )
            expected = {
                name for name in ("migration_base", "migration_extra") if name in tables
            }
            assert {row[0] for row in owners} == expected
        assert executor.status()["applied_revisions"] == revisions
        if verify_artifact is not None:
            verify_artifact(extra)

    def recover(action, direction: str) -> None:
        try:
            action()
        except ExecutionError as error:
            assert str(error.__cause__) == f"injected {direction} failure"
            assert executor.rollback(error.execution_id) == "rolled_back"
            assert executor.rollback(error.execution_id) == "rolled_back"
        else:
            raise AssertionError(f"{direction} unexpectedly committed")

    recover(lambda: executor.upgrade(acknowledge_forward_only=True), "upgrade")
    verify([], extra=False)
    fault = None
    executor.upgrade(acknowledge_forward_only=True)
    verify(["base", "head"], extra=True)
    fault = "downgrade"
    recover(lambda: executor.downgrade(previous), "downgrade")
    verify(["base", "head"], extra=True)
    fault = None
    execution_id, plan = executor.downgrade(previous)
    assert [step.revision for step in plan.ordered] == ["head"]
    assert executor.rollback(execution_id) == "committed"
    verify(["base"], extra=False)
    assert [step.revision for step in executor.upgrade()[1].ordered] == ["head"]
    verify(["base", "head"], extra=True)
