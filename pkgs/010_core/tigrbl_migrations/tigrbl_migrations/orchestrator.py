"""Composition-aware planning and execution over a migration ledger."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .composition import StorageComposition
from .errors import GraphError, LedgerError, MigrationError
from .ledger import MigrationLedger
from .migration import (
    Migration,
    MigrationGraph,
    MigrationKind,
    MigrationPlan,
    build_plan,
)


@dataclass(slots=True)
class MigrationOrchestrator:
    composition: StorageComposition
    migrations: tuple[Migration, ...]
    ledger: MigrationLedger
    artifact_versions: Mapping[str, str]

    def graph(self) -> MigrationGraph:
        return self.composition.graph(self.migrations)

    def plan(self, *, bootstrap: bool = True) -> MigrationPlan:
        return build_plan(
            self.graph(),
            applied=self.ledger.applied_revisions(bootstrap=bootstrap),
            declared_heads=self.composition.declared_heads,
        )

    def apply(
        self, *, acknowledge_forward_only: bool = False, execution_id: str | None = None
    ) -> MigrationPlan:
        self.ledger.bootstrap()
        execution_id = self.ledger.acquire_lock(execution_id)
        completed = False
        try:
            plan = self.plan()
            if plan.forward_only and not acknowledge_forward_only:
                completed = True
                raise MigrationError(
                    "forward-only migrations require acknowledgement: "
                    + ", ".join(plan.forward_only)
                )
            self._verify_history(self.graph(), plan.already_applied)
            by_component = self.composition.by_component
            for migration in plan.ordered:
                manifest = by_component[migration.component]
                if migration.kind is MigrationKind.STANDARD:
                    assert migration.upgrade is not None
                    migration.upgrade(self.ledger.migration_connection)
                    mode = "executed"
                elif migration.kind is MigrationKind.ADOPT:
                    mode = "adopted"
                else:
                    assert migration.transfer_source and migration.transfer_destination
                    self.ledger.transfer_objects(
                        migration.transferred_objects,
                        source=migration.transfer_source,
                        destination=migration.transfer_destination,
                        revision=migration.revision,
                    )
                    mode = "transferred"
                self.ledger.record_migration(
                    migration,
                    artifact_version=self.artifact_versions[migration.component],
                    execution_id=execution_id,
                    application_mode=mode,
                )
                if migration.kind is not MigrationKind.TRANSFER:
                    self.ledger.claim_objects(
                        manifest,
                        revision=migration.revision,
                        state="active",
                    )
            for manifest in self.composition.manifests:
                self.ledger.record_component(
                    manifest,
                    artifact_version=self.artifact_versions[manifest.component_id],
                )
            completed = True
            return plan
        finally:
            if completed:
                self.ledger.release_lock(execution_id)

    def _verify_history(self, graph: MigrationGraph, applied) -> None:
        for revision in applied:
            migration = graph.migrations[revision]
            if (
                self.ledger.recorded_checksum(
                    component=migration.component, revision=revision
                )
                != migration.checksum()
            ):
                raise LedgerError(
                    f"migration {revision} checksum differs from the ledger"
                )

    def plan_downgrade(
        self, target: StorageComposition, *, bootstrap: bool = True
    ) -> MigrationPlan:
        graph = self.graph()
        current = self.plan(bootstrap=bootstrap)
        if current.ordered:
            raise GraphError(
                "downgrade requires the composition to describe the installed heads"
            )
        if target.by_component.keys() != self.composition.by_component.keys():
            raise GraphError(
                "downgrade requires a target manifest for every installed component"
            )
        kept = set()
        for component, revision in target.declared_heads.items():
            if (
                revision not in graph.migrations
                or graph.migrations[revision].component != component
            ):
                raise GraphError(f"invalid downgrade head {revision} for {component}")
            if revision not in graph.closure(
                self.composition.declared_heads[component]
            ):
                raise GraphError(f"downgrade head {revision} is not an ancestor")
            kept.update(graph.closure(revision))
        target.graph(tuple(graph.migrations[revision] for revision in kept))
        ordered = tuple(
            graph.migrations[revision]
            for revision in reversed(current.already_applied)
            if revision not in kept
        )
        for migration in ordered:
            if migration.kind is not MigrationKind.STANDARD or not migration.reversible:
                raise MigrationError(
                    f"revision {migration.revision} has no supported inverse"
                )
        self._verify_history(graph, current.already_applied)
        return MigrationPlan(
            ordered=ordered,
            already_applied=current.already_applied,
            forward_only=(),
            resulting_heads=target.declared_heads,
        )

    def downgrade(
        self, target: StorageComposition, *, execution_id: str | None = None
    ) -> MigrationPlan:
        """Reverse to explicitly selected historical manifests in the caller's transaction."""
        self.ledger.bootstrap()
        execution_id = self.ledger.acquire_lock(execution_id)
        completed = False
        try:
            plan = self.plan_downgrade(target)
            for migration in plan.ordered:
                assert migration.downgrade is not None
                migration.downgrade(self.ledger.migration_connection)
                self.ledger.revert_revision(migration)
            for manifest in target.manifests:
                self.ledger.reconcile_objects(manifest)
                self.ledger.record_component(
                    manifest,
                    artifact_version=self.artifact_versions[manifest.component_id],
                )
            completed = True
            return plan
        finally:
            if completed:
                self.ledger.release_lock(execution_id)
