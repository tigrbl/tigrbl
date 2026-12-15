"""Execute migrations according to the provider’s declared recovery guarantees."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from .composition import StorageComposition
from .errors import ExecutionError, LedgerError, MigrationError
from .ledger import MigrationLedger
from .migration import Migration, MigrationPlan
from .orchestrator import MigrationOrchestrator
from .provider import MigrationProvider


@dataclass(slots=True)
class MigrationExecutor:
    provider: MigrationProvider
    composition: StorageComposition
    migrations: tuple[Migration, ...]
    artifact_versions: Mapping[str, str]

    def _require_execution(self, direction: str) -> bool:
        """Validate before opening a writer. Return whether DDL can commit independently."""
        caps = getattr(self.provider, "capabilities", None)
        for guarantee in ("durable_ledger", "execution_lock", direction):
            if getattr(caps, guarantee, False) is not True:
                raise MigrationError(
                    f"migration provider does not guarantee {guarantee}"
                )
        mode = getattr(caps, "transaction_mode", None)
        transactional = getattr(caps, "transactional_ddl", None)
        rollback = getattr(caps, "rollback_on_failure", None)
        if mode == "forward_only":
            if (
                direction != "upgrade"
                or rollback is not False
                or transactional is not False
            ):
                raise MigrationError(
                    "forward-only providers cannot downgrade or roll back DDL"
                )
            return True
        if (
            mode not in ("native", "versioned")
            or transactional is not True
            or rollback is not True
        ):
            raise MigrationError(
                "provider must declare atomic or forward-only execution"
            )
        return False

    def _runner(self, ledger: MigrationLedger) -> MigrationOrchestrator:
        return MigrationOrchestrator(
            self.composition,
            self.migrations,
            ledger,
            self.artifact_versions,
        )

    def status(self) -> dict:
        with self.provider.inspect_ledger() as ledger:
            revisions = (
                sorted(ledger.applied_revisions(bootstrap=False))
                if ledger is not None
                else []
            )
            incomplete = ledger.pending_executions() if ledger is not None else []
            return {
                "applied_revisions": revisions,
                "incomplete_executions": [
                    {"execution_id": execution_id, "direction": direction}
                    for execution_id, direction in incomplete
                ],
            }

    def preview(self, target: StorageComposition | None = None) -> MigrationPlan:
        with self.provider.inspect_ledger() as ledger:
            if ledger is None:
                if target is not None:
                    raise LedgerError("no installed revisions to downgrade")
                from .migration import build_plan

                return build_plan(
                    self.composition.graph(self.migrations),
                    applied=(),
                    declared_heads=self.composition.declared_heads,
                )
            runner = self._runner(ledger)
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
        direction = "upgrade" if target is None else "downgrade"
        forward_only = self._require_execution(direction)
        if forward_only and not acknowledge_forward_only:
            raise MigrationError(
                "nontransactional DDL requires forward-only acknowledgement"
            )
        execution_id = str(uuid4())
        try:
            with self.provider.transaction() as connection:
                ledger = self.provider.ledger(connection)
                ledger.bootstrap()
                if forward_only and (pending := ledger.pending_executions()):
                    execution_id = pending[0][0]
                    raise LedgerError(
                        f"unresolved forward-only execution {execution_id} requires manual reconciliation"
                    )
                before = ledger.snapshot()
                ledger.begin_execution(execution_id, direction, before)
            with self.provider.transaction() as connection:
                runner = self._runner(self.provider.ledger(connection))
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
            raise ExecutionError(
                execution_id, direction, manual_review=forward_only
            ) from error
        return execution_id, plan

    def rollback(self, execution_id: str) -> str:
        """Verify an aborted transaction or report an already committed execution."""
        self._require_execution("rollback_on_failure")
        with self.provider.transaction() as connection:
            ledger = self.provider.ledger(connection)
            ledger.bootstrap()
            recorded = ledger.execution(execution_id)
            if recorded is None:
                raise LedgerError("unknown migration execution")
            initial_state, outcome = recorded
            if outcome in {"committed", "rolled_back"}:
                return str(outcome)
            if ledger.snapshot() != initial_state:
                raise LedgerError(
                    "schema ledger or ownership changed after execution intent"
                )
            ledger.complete_execution(execution_id, "rolled_back")
            return "rolled_back"
