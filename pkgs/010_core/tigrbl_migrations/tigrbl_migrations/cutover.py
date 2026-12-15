"""Cutover activation under the same barrier as affected writers."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .backfill import Backfill
from .errors import MigrationError
from .provider import BackfillProvider


@dataclass(frozen=True, slots=True)
class CutoverReceipt:
    job_id: str
    generation: int

    def require_compatible(self, generations: Collection[int]) -> None:
        if self.generation not in generations:
            raise MigrationError("application does not enforce the active generation")


def read_cutover_receipts(
    provider: BackfillProvider, job_ids: tuple[str, ...]
) -> tuple[CutoverReceipt, ...]:
    """Read durable receipts without arming capture or importing projectors."""
    active = provider.active_generations(job_ids)
    receipts = []
    for job_id in job_ids:
        if job_id not in active:
            raise MigrationError(f"cutover job is not active: {job_id}")
        receipts.append(CutoverReceipt(job_id, active[job_id]))
    return tuple(receipts)


def activate(
    backfill: Backfill, *, generation: int, verify: Callable[[Any], bool]
) -> CutoverReceipt:
    return activate_group((backfill,), generation=generation, verify=verify)[0]


def activate_group(
    backfills: tuple[Backfill, ...], *, generation: int, verify: Callable[[Any], bool]
) -> tuple[CutoverReceipt, ...]:
    """Advance related jobs under one writer barrier and commit."""
    if not backfills:
        raise ValueError("cutover requires at least one backfill")
    provider = backfills[0].provider
    if any(backfill.provider is not provider for backfill in backfills):
        raise ValueError("cutover jobs must share one provider")
    if len({backfill.job_id for backfill in backfills}) != len(backfills):
        raise ValueError("cutover jobs must be distinct")
    active = generation + 1
    receipts = tuple(CutoverReceipt(backfill.job_id, active) for backfill in backfills)
    with provider.transaction() as connection:
        states = [backfill._state(connection) for backfill in backfills]
        if all(
            phase == "active" and current == active for current, _, _, phase in states
        ):
            return receipts
        if any(
            phase != "capturing" or current != generation or not complete
            for current, _, complete, phase in states
        ):
            raise MigrationError("backfill generation is not eligible for cutover")
        for backfill in backfills:
            if backfill._store(connection).pending(1):
                raise MigrationError("backfill changes remain to be replayed")
        if not verify(connection):
            raise MigrationError("backfill verification failed")
        for backfill in backfills:
            backfill._store(connection).mark_active(active)
        return receipts
