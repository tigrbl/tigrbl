"""Capture committed PostgreSQL writes without changing source clients."""

import re
from hashlib import sha256

from sqlalchemy import inspect, text
from .backfill import Backfill
from .errors import MigrationError

from .postgres_provider import PostgresMigrationProvider, _MIGRATION_LOCK


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", value):
        raise ValueError(f"unsupported backfill identifier: {value!r}")
    return '"' + value + '"'


def start_backfill_capture(
    backfill: Backfill,
    *,
    generation: int,
    table: str,
    key: str | tuple[str, ...],
    columns: tuple[str, ...],
    active_writer: str | None = None,
) -> None:
    """Arm capture in the provider's current schema for one source table.

    Select only columns the projector needs. Its scan must use the same
    primary-key text and object shape. Composite keys use PostgreSQL's text
    representation of a JSON array. An optional distinct login role can
    continue writing after cutover.
    """
    if not isinstance(backfill.provider, PostgresMigrationProvider):
        raise TypeError("automatic PostgreSQL capture requires its migration provider")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,255}", backfill.job_id):
        raise ValueError("unsupported backfill job identifier")
    quoted_table = _identifier(table)
    keys = (key,) if isinstance(key, str) else key
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("capture requires distinct key columns")
    quoted_keys = tuple(map(_identifier, keys))

    def encoded_key(row):
        values = ", ".join(f"{row}.{column}" for column in quoted_keys)
        if len(quoted_keys) == 1:
            return f"{values}::text"
        return f"jsonb_build_array({values})::text"

    old_key, new_key = encoded_key("OLD"), encoded_key("NEW")
    active_role = _identifier(active_writer)[1:-1] if active_writer else ""
    if not columns or len(set(columns)) != len(columns):
        raise ValueError("select distinct payload columns")
    payload = ", ".join(f"'{column}', NEW.{_identifier(column)}" for column in columns)
    identity = repr((backfill.job_id, table, keys, columns, generation, active_role))
    prefix = "tigrbl_capture_" + sha256(identity.encode()).hexdigest()[:32]
    job = backfill.job_id

    def install(connection, created: bool) -> None:
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
        namespace = _identifier(schema)
        source = f"{namespace}.{quoted_table}"
        function = f"{namespace}.{_identifier(prefix)}"
        guard, recorder = prefix + "_guard", prefix + "_row"
        if not created:
            installed = connection.execute(
                text(
                    "SELECT count(*) FROM pg_catalog.pg_trigger t "
                    "JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid "
                    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = :schema AND c.relname = :table "
                    "AND t.tgname IN (:guard, :recorder) AND t.tgenabled = 'O'"
                ),
                dict(schema=schema, table=table, guard=guard, recorder=recorder),
            ).scalar_one()
            if installed != 2:
                raise MigrationError(
                    "existing PostgreSQL capture does not match this job"
                )
            return
        if table in {"tigrbl_backfills", "tigrbl_backfill_changes"}:
            raise ValueError("capture requires a source outside the backfill ledger")
        connection.exec_driver_sql(f"LOCK TABLE {source} IN SHARE ROW EXCLUSIVE MODE")
        inspector = inspect(connection)
        if inspector.get_pk_constraint(table, schema=schema)[
            "constrained_columns"
        ] != list(keys):
            raise ValueError(
                "capture requires the source primary key in declared order"
            )
        source_columns = {
            column["name"] for column in inspector.get_columns(table, schema=schema)
        }
        if set(columns) - source_columns:
            raise ValueError("capture payload lists columns absent from the source")
        connection.exec_driver_sql(f"""
            CREATE FUNCTION {function}() RETURNS trigger
            LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog AS $capture$
            DECLARE
                job_generation integer;
                job_phase text;
            BEGIN
                IF current_setting('transaction_isolation') <> 'read committed' THEN
                    RAISE EXCEPTION 'backfill writes require read committed isolation';
                END IF;
                PERFORM pg_advisory_xact_lock({_MIGRATION_LOCK}::bigint);
                SELECT generation, phase INTO job_generation, job_phase
                    FROM {namespace}.tigrbl_backfills WHERE job_id = '{job}';
                IF TG_OP = 'TRUNCATE' THEN
                    RAISE EXCEPTION 'cannot truncate a captured backfill source';
                END IF;
                IF job_phase = 'active' AND job_generation = {int(generation) + 1}
                   AND session_user = '{active_role}' THEN
                    RETURN NULL;
                END IF;
                IF job_generation IS DISTINCT FROM {int(generation)}
                   OR job_phase IS DISTINCT FROM 'capturing' THEN
                    RAISE EXCEPTION 'backfill source generation is no longer writable';
                END IF;
                IF TG_LEVEL = 'STATEMENT' THEN
                    RETURN NULL;
                END IF;
                IF TG_OP = 'DELETE' OR
                    (TG_OP = 'UPDATE' AND {old_key} IS DISTINCT FROM {new_key}) THEN
                    INSERT INTO {namespace}.tigrbl_backfill_changes
                        (job_id, row_key, payload, pending)
                    VALUES ('{job}', {old_key}, 'null', 1)
                    ON CONFLICT (job_id, row_key)
                    DO UPDATE SET payload = EXCLUDED.payload, pending = 1;
                END IF;
                IF TG_OP <> 'DELETE' THEN
                    INSERT INTO {namespace}.tigrbl_backfill_changes
                        (job_id, row_key, payload, pending)
                    VALUES ('{job}', {new_key},
                            jsonb_build_object({payload})::text, 1)
                    ON CONFLICT (job_id, row_key)
                    DO UPDATE SET payload = EXCLUDED.payload, pending = 1;
                END IF;
                RETURN NULL;
            END;
            $capture$
        """)
        connection.exec_driver_sql(
            f"CREATE TRIGGER {_identifier(guard)} "
            f"BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON {source} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION {function}()"
        )
        connection.exec_driver_sql(
            f"CREATE TRIGGER {_identifier(recorder)} AFTER INSERT OR UPDATE OR DELETE "
            f"ON {source} FOR EACH ROW EXECUTE FUNCTION {function}()"
        )

    backfill.start(generation=generation, install_capture=install)
