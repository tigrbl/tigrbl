"""Database-independent migration provider contracts."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Protocol

from .ledger import MigrationLedger


class ExecutionCapabilities(Protocol):
    """Provider guarantees required by the executor, independent of engine packages."""

    @property
    def upgrade(self) -> bool: ...
    @property
    def downgrade(self) -> bool: ...
    @property
    def durable_ledger(self) -> bool: ...
    @property
    def execution_lock(self) -> bool: ...
    @property
    def transactional_ddl(self) -> bool: ...
    @property
    def rollback_on_failure(self) -> bool: ...
    @property
    def transaction_mode(self) -> str | None: ...


class MigrationProvider(Protocol):
    @property
    def capabilities(self) -> ExecutionCapabilities: ...

    def transaction(self) -> AbstractContextManager[Any]:
        """Serialize writers. Only atomic providers guarantee rollback of DDL."""

    def ledger(self, connection: Any) -> MigrationLedger:
        """Bind the ledger to this active transaction."""

    def inspect_ledger(self) -> AbstractContextManager[MigrationLedger | None]:
        """Read a consistent ledger without bootstrapping an empty store."""


class BackfillStore(Protocol):
    """Engine persistence operations for one job on the caller's transaction."""

    def initialize(self, generation: int) -> bool: ...
    def state(self) -> tuple[int, str | None, bool, str]: ...
    def capture(self, key: str, value: Any) -> None: ...
    def captured(self, key: str) -> bool: ...
    def checkpoint(self, cursor: str | None, complete: bool) -> None: ...
    def pending(self, limit: int) -> list[tuple[str, Any]]: ...
    def acknowledge(self, key: str) -> None: ...
    def mark_active(self, generation: int) -> None: ...


class BackfillProvider(Protocol):
    def transaction(self) -> AbstractContextManager[Any]: ...
    def backfill_store(self, connection: Any, job_id: str) -> BackfillStore: ...
    def active_generations(self, job_ids: tuple[str, ...]) -> dict[str, int]:
        """Return active jobs from a single consistent, read-only inspection."""
