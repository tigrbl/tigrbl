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
    transaction_mode: Literal["native", "versioned"] | None = None
    online_backfill: bool = False
    cutover_barrier: bool = False
