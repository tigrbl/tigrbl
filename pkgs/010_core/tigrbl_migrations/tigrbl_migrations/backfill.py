"""Checkpointed backfill for writers participating in the provider barrier."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import MigrationError
from .ledger import _execute, _rows
from .provider import MigrationProvider


@dataclass(frozen=True, slots=True)
class Backfill:
    provider: MigrationProvider
    job_id: str
    scan: Callable[[Any, str | None, int], Sequence[tuple[str, Any]]]
    project: Callable[[Any, str, Any], None]

    def start(
        self,
        *,
        generation: int,
        install_capture: Callable[[Any, bool], None] | None = None,
    ) -> None:
        """Initialize the checkpoint and optionally arm provider capture atomically.

        The callback receives the open provider transaction and whether the job
        was just created. On a retry it must verify the existing capture.
        """
        with self.provider.transaction() as connection:
            _execute(
                connection,
                """CREATE TABLE IF NOT EXISTS tigrbl_backfills (
                job_id VARCHAR(255) PRIMARY KEY, generation INTEGER NOT NULL,
                cursor_key TEXT, scan_complete INTEGER NOT NULL, phase VARCHAR(16) NOT NULL
            )""",
            )
            _execute(
                connection,
                """CREATE TABLE IF NOT EXISTS tigrbl_backfill_changes (
                job_id VARCHAR(255) NOT NULL, row_key VARCHAR(255) NOT NULL,
                payload TEXT NOT NULL, pending INTEGER NOT NULL,
                PRIMARY KEY (job_id, row_key)
            )""",
            )
            rows = _rows(
                _execute(
                    connection,
                    "SELECT generation FROM tigrbl_backfills WHERE job_id = ?",
                    (self.job_id,),
                )
            )
            if rows:
                if rows[0][0] != generation:
                    raise MigrationError(
                        "backfill already started at another generation"
                    )
                if install_capture is not None:
                    install_capture(connection, False)
                return
            _execute(
                connection,
                "INSERT INTO tigrbl_backfills (job_id, generation, scan_complete, phase) VALUES (?, ?, 0, ?)",
                (self.job_id, generation, "capturing"),
            )
            if install_capture is not None:
                install_capture(connection, True)

    def _state(self, connection) -> tuple[int, str | None, bool, str]:
        rows = _rows(
            _execute(
                connection,
                "SELECT generation, cursor_key, scan_complete, phase FROM tigrbl_backfills WHERE job_id = ?",
                (self.job_id,),
            )
        )
        if not rows:
            raise MigrationError("backfill has not started")
        generation, cursor, complete, phase = rows[0]
        return generation, cursor, bool(complete), phase

    def capture(self, connection, *, generation: int, key: str, value: Any) -> None:
        """Record the final row or a null tombstone in the source writer's transaction."""
        active, _, _, phase = self._state(connection)
        if generation != active or phase != "capturing":
            raise MigrationError(
                "writer generation no longer participates in this backfill"
            )
        encoded = json.dumps(value, allow_nan=False)
        if self._captured(connection, key):
            _execute(
                connection,
                "UPDATE tigrbl_backfill_changes SET payload = ?, pending = 1 WHERE job_id = ? AND row_key = ?",
                (encoded, self.job_id, key),
            )
        else:
            _execute(
                connection,
                "INSERT INTO tigrbl_backfill_changes (job_id, row_key, payload, pending) VALUES (?, ?, ?, 1)",
                (self.job_id, key, encoded),
            )

    def _captured(self, connection, key: str) -> bool:
        return bool(
            _rows(
                _execute(
                    connection,
                    "SELECT row_key FROM tigrbl_backfill_changes WHERE job_id = ? AND row_key = ?",
                    (self.job_id, key),
                )
            )
        )

    def scan_batch(self, limit: int) -> int:
        if limit <= 0:
            raise ValueError("batch limit must be positive")
        with self.provider.transaction() as connection:
            _, cursor, complete, phase = self._state(connection)
            if complete or phase != "capturing":
                return 0
            batch = self.scan(connection, cursor, limit)
            if len(batch) > limit:
                raise MigrationError("backfill scan exceeded the requested batch size")
            for key, value in batch:
                if cursor is not None and key <= cursor:
                    raise MigrationError(
                        "backfill keys must strictly advance the checkpoint"
                    )
                if not self._captured(connection, key):
                    self.project(connection, key, value)
                cursor = key
            _execute(
                connection,
                "UPDATE tigrbl_backfills SET cursor_key = ?, scan_complete = ? WHERE job_id = ?",
                (cursor, int(not batch), self.job_id),
            )
            return len(batch)

    def replay_batch(self, limit: int) -> int:
        if limit <= 0:
            raise ValueError("batch limit must be positive")
        with self.provider.transaction() as connection:
            _, _, _, phase = self._state(connection)
            if phase != "capturing":
                return 0
            rows = _rows(
                _execute(
                    connection,
                    "SELECT row_key, payload FROM tigrbl_backfill_changes "
                    "WHERE job_id = ? AND pending = 1 ORDER BY row_key LIMIT ?",
                    (self.job_id, limit),
                )
            )
            for key, payload in rows:
                self.project(connection, key, json.loads(payload))
                _execute(
                    connection,
                    "UPDATE tigrbl_backfill_changes SET pending = 0 WHERE job_id = ? AND row_key = ?",
                    (self.job_id, key),
                )
            return len(rows)
