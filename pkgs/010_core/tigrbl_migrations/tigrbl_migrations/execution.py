"""Shared transactional execution and reconciliation of failed executions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from .composition import StorageComposition
from .errors import ExecutionError, LedgerError
from .migration import Migration, MigrationPlan
from .orchestrator import MigrationOrchestrator
from .provider import MigrationProvider, _ledger_for


@dataclass(slots=True)
class MigrationExecutor:
    provider: MigrationProvider
    composition: StorageComposition
    migrations: tuple[Migration, ...]
    artifact_versions: Mapping[str, str]

    def _runner(self, connection) -> MigrationOrchestrator:
        return MigrationOrchestrator(
            self.composition,
            self.migrations,
            _ledger_for(self.provider, connection),
            self.artifact_versions,
        )

    def status(self) -> dict:
        with self.provider.inspect() as (connection, tables):
            revisions = []
            incomplete = []
            if "tigrbl_schema_migrations" in tables:
                revisions = sorted(
                    self._runner(connection).ledger.applied_revisions(bootstrap=False)
                )
            if "tigrbl_migration_executions" in tables:
                incomplete = self._runner(connection).ledger.pending_executions()
            return {
                "applied_revisions": revisions,
                "incomplete_executions": [
                    {"execution_id": execution_id, "direction": direction}
                    for execution_id, direction in incomplete
                ],
            }

    def preview(self, target: StorageComposition | None = None) -> MigrationPlan:
        with self.provider.inspect() as (connection, tables):
            runner = self._runner(connection)
            if "tigrbl_schema_migrations" not in tables:
                if target is not None:
                    raise LedgerError("no installed revisions to downgrade")
                from .migration import build_plan

                return build_plan(
                    runner.graph(),
                    applied=(),
                    declared_heads=self.composition.declared_heads,
                )
            if target is None:
                return runner.plan(bootstrap=False)
            return runner.plan_downgrade(target, bootstrap=False)

    def upgrade(
        self, *, acknowledge_forward_only: bool = False
    ) -> tuple[str, MigrationPlan]:
        return self._run(None, acknowledge_forward_only=acknowledge_forward_only)

    def downgrade(self, target: StorageComposition) -> tuple[str, MigrationPlan]:
        return self._run(target)

    def _run(
        self,
        target: StorageComposition | None,
        *,
        acknowledge_forward_only: bool = False,
    ) -> tuple[str, MigrationPlan]:
        execution_id = str(uuid4())
        direction = "upgrade" if target is None else "downgrade"
        try:
            with self.provider.transaction() as connection:
                ledger = self._runner(connection).ledger
                ledger.bootstrap()
                before = ledger.snapshot()
                ledger.begin_execution(execution_id, direction, before)
            with self.provider.transaction() as connection:
                runner = self._runner(connection)
                recorded = runner.ledger.execution(execution_id)
                if recorded is None:
                    raise LedgerError("unknown migration execution")
                _, outcome = recorded
                if outcome != "pending":
                    raise LedgerError("migration execution was already resolved")
                if target is not None and runner.ledger.snapshot() != before:
                    raise LedgerError("schema changed after recording downgrade intent")
                if target is None:
                    plan = runner.apply(
                        acknowledge_forward_only=acknowledge_forward_only,
                        execution_id=execution_id,
                    )
                else:
                    plan = runner.downgrade(target, execution_id=execution_id)
                runner.ledger.complete_execution(execution_id, "committed")
        except Exception as error:
            raise ExecutionError(execution_id, direction) from error
        return execution_id, plan

    def rollback(self, execution_id: str) -> str:
        """Verify an aborted transaction or report an already committed execution."""
        with self.provider.transaction() as connection:
            ledger = self._runner(connection).ledger
            ledger.bootstrap()
            recorded = ledger.execution(execution_id)
            if recorded is None:
                raise LedgerError("unknown migration execution")
            initial_state, outcome = recorded
            if outcome in {"committed", "rolled_back"}:
                return str(outcome)
            if ledger.snapshot() != json.loads(initial_state):
                raise LedgerError(
                    "schema ledger or ownership changed after execution intent"
                )
            ledger.complete_execution(execution_id, "rolled_back")
            return "rolled_back"
