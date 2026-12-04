"""Cutover activation under the same barrier as affected writers."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .backfill import Backfill
from .errors import MigrationError
from .ledger import _execute, _rows


@dataclass(frozen=True, slots=True)
class CutoverReceipt:
    job_id: str
    generation: int

    def require_compatible(self, generations: Collection[int]) -> None:
        if self.generation not in generations:
            raise MigrationError("application does not enforce the active generation")


def activate(
    backfill: Backfill, *, generation: int, verify: Callable[[Any], bool]
) -> CutoverReceipt:
    with backfill.provider.transaction() as connection:
        current, _, complete, phase = backfill._state(connection)
        if phase == "active" and current == generation + 1:
            return CutoverReceipt(backfill.job_id, current)
        if phase != "capturing" or current != generation or not complete:
            raise MigrationError("backfill generation is not eligible for cutover")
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
        active = generation + 1
        _execute(
            connection,
            "UPDATE tigrbl_backfills SET phase = ?, generation = ? WHERE job_id = ?",
            ("active", active, backfill.job_id),
        )
        return CutoverReceipt(backfill.job_id, active)
