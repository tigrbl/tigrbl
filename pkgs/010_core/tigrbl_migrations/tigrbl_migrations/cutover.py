"""Cutover activation under the same barrier as affected writers."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .backfill import Backfill
from .errors import MigrationError
from .ledger import _execute, _rows
from .provider import MigrationProvider


@dataclass(frozen=True, slots=True)
class CutoverReceipt:
    job_id: str
    generation: int

    def require_compatible(self, generations: Collection[int]) -> None:
        if self.generation not in generations:
            raise MigrationError("application does not enforce the active generation")


def read_cutover_receipts(
    provider: MigrationProvider, job_ids: tuple[str, ...]
) -> tuple[CutoverReceipt, ...]:
    """Read durable receipts without arming capture or importing projectors."""
    with provider.inspect() as (connection, tables):
        if "tigrbl_backfills" not in tables:
            raise MigrationError("cutover ledger is absent")
        receipts = []
        for job_id in job_ids:
            rows = _rows(
                _execute(
                    connection,
                    "SELECT generation FROM tigrbl_backfills WHERE job_id = ? AND phase = 'active'",
                    (job_id,),
                )
            )
            if not rows:
                raise MigrationError(f"cutover job is not active: {job_id}")
            receipts.append(CutoverReceipt(job_id, rows[0][0]))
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
            pending = _rows(
                _execute(
                    connection,
                    "SELECT row_key FROM tigrbl_backfill_changes WHERE job_id = ? AND pending = 1 LIMIT 1",
                    (backfill.job_id,),
                )
            )
            if pending:
                raise MigrationError("backfill changes remain to be replayed")
        if not verify(connection):
            raise MigrationError("backfill verification failed")
        for backfill in backfills:
            _execute(
                connection,
                "UPDATE tigrbl_backfills SET phase = ?, generation = ? WHERE job_id = ?",
                ("active", active, backfill.job_id),
            )
        return receipts
