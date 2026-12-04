"""Checkpointed PostgreSQL source snapshots for dependent cutover jobs."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from tigrbl_migrations import Backfill

from ._migration_provider import PostgresMigrationProvider
from .backfill import _identifier, start_backfill_capture


@dataclass(frozen=True, slots=True)
class PostgresSourceSnapshot:
    backfill: Backfill
    verify: Callable[[Any], bool]
    discard_payloads: Callable[[Any], None]


def source_snapshot(
    provider: PostgresMigrationProvider,
    *,
    job_id: str,
    table: str,
    key: tuple[str, ...],
    columns: tuple[str, ...],
    generation: int,
    active_writer: str,
) -> PostgresSourceSnapshot:
    """Capture and verify selected source fields through a durable snapshot."""
    keys = ", ".join(map(_identifier, key))
    key_sql = f"{keys}::text" if len(key) == 1 else f"jsonb_build_array({keys})::text"
    payload = ", ".join(f"'{column}', {_identifier(column)}" for column in columns)
    with provider.transaction() as connection:
        schema = _identifier(
            connection.exec_driver_sql("SELECT current_schema()").scalar_one()
        )
        projection = f"{schema}.tigrbl_backfill_projection"
        connection.exec_driver_sql(
            f"CREATE TABLE IF NOT EXISTS {projection} (job_id text NOT NULL, "
            'row_key text COLLATE "C" NOT NULL, payload jsonb NOT NULL, '
            "PRIMARY KEY (job_id, row_key))"
        )
    source = (
        f'SELECT ({key_sql}) COLLATE "C" AS row_key, '
        f"jsonb_build_object({payload}) AS payload FROM {schema}.{_identifier(table)}"
    )

    def scan(connection, cursor, limit):
        return connection.execute(
            text(
                f"SELECT row_key, payload FROM ({source}) AS source_rows "
                "WHERE (CAST(:cursor AS text) IS NULL OR row_key > :cursor) "
                "ORDER BY row_key LIMIT :limit"
            ),
            dict(cursor=cursor, limit=limit),
        ).all()

    def project(connection, row_key, value):
        parameters = dict(job_id=job_id, row_key=row_key)
        if value is None:
            connection.execute(
                text(
                    f"DELETE FROM {projection} WHERE job_id = :job_id AND row_key = :row_key"
                ),
                parameters,
            )
        else:
            connection.execute(
                text(
                    f"INSERT INTO {projection} (job_id, row_key, payload) "
                    "VALUES (:job_id, :row_key, CAST(:payload AS jsonb)) "
                    "ON CONFLICT (job_id, row_key) DO UPDATE SET payload = EXCLUDED.payload"
                ),
                dict(parameters, payload=json.dumps(value, allow_nan=False)),
            )

    def verify(connection):
        target = f"SELECT row_key, payload FROM {projection} WHERE job_id = :job_id"
        difference = text(
            f"SELECT EXISTS (({source} EXCEPT {target}) UNION ALL ({target} EXCEPT {source}))"
        )
        return not connection.scalar(difference, {"job_id": job_id})

    def discard_payloads(connection):
        # Activation owns the writer barrier, so no capture can race cleanup.
        for table_name in ("tigrbl_backfill_projection", "tigrbl_backfill_changes"):
            connection.execute(
                text(f"DELETE FROM {schema}.{table_name} WHERE job_id = :job_id"),
                {"job_id": job_id},
            )

    backfill = Backfill(provider, job_id, scan, project)
    start_backfill_capture(
        backfill,
        generation=generation,
        table=table,
        key=key,
        columns=columns,
        active_writer=active_writer,
    )
    return PostgresSourceSnapshot(backfill, verify, discard_payloads)
