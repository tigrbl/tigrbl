"""SQL persistence for engine-owned backfill checkpoints and cutover."""

import json
from dataclasses import dataclass
from typing import Any

from tigrbl_migrations.errors import MigrationError

from .sql_ledger import _execute, _rows


@dataclass
class SQLBackfillStore:
    connection: Any
    job_id: str

    def initialize(self, generation):
        connection = self.connection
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
                raise MigrationError("backfill already started at another generation")
            return False
        _execute(
            connection,
            "INSERT INTO tigrbl_backfills (job_id, generation, scan_complete, phase) VALUES (?, ?, 0, ?)",
            (self.job_id, generation, "capturing"),
        )
        return True

    def state(self) -> tuple[int, str | None, bool, str]:
        rows = _rows(
            _execute(
                self.connection,
                "SELECT generation, cursor_key, scan_complete, phase FROM tigrbl_backfills WHERE job_id = ?",
                (self.job_id,),
            )
        )
        if not rows:
            raise MigrationError("backfill has not started")
        generation, cursor, complete, phase = rows[0]
        return generation, cursor, bool(complete), phase

    def capture(self, key, value):
        connection = self.connection
        encoded = json.dumps(value, allow_nan=False)
        if self.captured(key):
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

    def captured(self, key: str) -> bool:
        connection = self.connection
        return bool(
            _rows(
                _execute(
                    connection,
                    "SELECT row_key FROM tigrbl_backfill_changes WHERE job_id = ? AND row_key = ?",
                    (self.job_id, key),
                )
            )
        )

    def checkpoint(self, cursor, complete):
        connection = self.connection
        _execute(
            connection,
            "UPDATE tigrbl_backfills SET cursor_key = ?, scan_complete = ? WHERE job_id = ?",
            (cursor, int(complete), self.job_id),
        )

    def pending(self, limit):
        connection = self.connection
        rows = _rows(
            _execute(
                connection,
                "SELECT row_key, payload FROM tigrbl_backfill_changes "
                "WHERE job_id = ? AND pending = 1 ORDER BY row_key LIMIT ?",
                (self.job_id, limit),
            )
        )
        return [(key, json.loads(payload)) for key, payload in rows]

    def acknowledge(self, key):
        connection = self.connection
        _execute(
            connection,
            "UPDATE tigrbl_backfill_changes SET pending = 0 WHERE job_id = ? AND row_key = ?",
            (self.job_id, key),
        )

    def mark_active(self, generation):
        _execute(
            self.connection,
            "UPDATE tigrbl_backfills SET phase = ?, generation = ? WHERE job_id = ?",
            ("active", generation, self.job_id),
        )
