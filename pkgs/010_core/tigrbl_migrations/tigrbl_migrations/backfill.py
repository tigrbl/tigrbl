"""Checkpointed backfill for writers participating in the provider barrier."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import MigrationError
from .provider import BackfillProvider


@dataclass(frozen=True, slots=True)
class Backfill:
    provider: BackfillProvider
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
            created = self._store(connection).initialize(generation)
            if install_capture is not None:
                install_capture(connection, created)

    def _store(self, connection):
        return self.provider.backfill_store(connection, self.job_id)

    def _state(self, connection):
        return self._store(connection).state()

    def capture(self, connection, *, generation: int, key: str, value: Any) -> None:
        """Record the final row or a null tombstone in the source writer's transaction."""
        active, _, _, phase = self._state(connection)
        if generation != active or phase != "capturing":
            raise MigrationError(
                "writer generation no longer participates in this backfill"
            )
        self._store(connection).capture(key, value)

    def scan_batch(self, limit: int) -> int:
        if limit <= 0:
            raise ValueError("batch limit must be positive")
        with self.provider.transaction() as connection:
            _, cursor, complete, phase = self._state(connection)
            if complete or phase != "capturing":
                return 0
            store = self._store(connection)
            batch = self.scan(connection, cursor, limit)
            if len(batch) > limit:
                raise MigrationError("backfill scan exceeded the requested batch size")
            for key, value in batch:
                if cursor is not None and key <= cursor:
                    raise MigrationError(
                        "backfill keys must strictly advance the checkpoint"
                    )
                if not store.captured(key):
                    self.project(connection, key, value)
                cursor = key
            store.checkpoint(cursor, not batch)
            return len(batch)

    def replay_batch(self, limit: int) -> int:
        if limit <= 0:
            raise ValueError("batch limit must be positive")
        with self.provider.transaction() as connection:
            _, _, _, phase = self._state(connection)
            if phase != "capturing":
                return 0
            store = self._store(connection)
            rows = store.pending(limit)
            for key, value in rows:
                self.project(connection, key, value)
                store.acknowledge(key)
            return len(rows)
