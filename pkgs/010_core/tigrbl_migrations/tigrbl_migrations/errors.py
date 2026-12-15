"""Fail-closed errors raised by component schema migration tooling."""


class MigrationError(RuntimeError):
    """Base class for migration contract failures."""


class ManifestError(MigrationError):
    """A component or storage manifest is malformed or incompatible."""


class GraphError(MigrationError):
    """A migration graph is incomplete, cyclic, or has invalid heads."""


class OwnershipError(MigrationError):
    """Database object ownership is missing, duplicated, or invalid."""


class LedgerError(MigrationError):
    """The persistent migration ledger is inconsistent."""


class LockError(MigrationError):
    """A migration execution lock cannot be acquired or released safely."""


class ExecutionError(MigrationError):
    """A transactional execution failed or its commit outcome is uncertain."""

    def __init__(
        self, execution_id: str, direction: str, *, manual_review: bool = False
    ) -> None:
        self.execution_id = execution_id
        message = f"{direction} execution {execution_id} failed"
        if manual_review:
            message += ". DDL may have committed. Check status and reconcile pending executions manually."
        super().__init__(message)
