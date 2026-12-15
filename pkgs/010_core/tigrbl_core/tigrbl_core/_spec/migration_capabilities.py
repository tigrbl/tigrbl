"""Versioned migration guarantees reported by engine providers."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class MigrationCapabilities:
    protocol_version: int = 1
    upgrade: bool = False
    downgrade: bool = False
    rollback_on_failure: bool = False
    transactional_ddl: bool = False
    transaction_mode: Literal["native", "versioned", "forward_only"] | None = None
    online_backfill: bool = False
    cutover_barrier: bool = False
    durable_ledger: bool = False
    execution_lock: bool = False
    resumable: bool = False

    @classmethod
    def atomic(cls, mode: Literal["native", "versioned"] = "native"):
        """A provider that commits application changes and metadata together."""
        return cls(
            upgrade=True,
            downgrade=True,
            rollback_on_failure=True,
            transactional_ddl=True,
            transaction_mode=mode,
            durable_ledger=True,
            execution_lock=True,
        )
