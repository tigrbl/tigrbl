"""Record advisory completion evidence for a bound ClickHouse query attempt."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class ReadAdmission:
    query_id: str
    generation: str
    username: str
    sql_sha256: str

    @classmethod
    def for_query(cls, generation: str, username: str, sql: str) -> ReadAdmission:
        return cls(uuid4().hex, generation, username, sha256(sql.encode()).hexdigest())

    def marker(self, root: str) -> str:
        return f"{root}/generations/{self.generation}/operation-{self.query_id}"

    def payload(self, *, reader_pin: str | None = None) -> bytes:
        record = {"admission": asdict(self)}
        if reader_pin is not None:
            record["reader_pin"] = reader_pin
        return json.dumps(record, sort_keys=True).encode()


def read_admission(record, marker, root) -> ReadAdmission | None:
    try:
        admission = ReadAdmission(**record["admission"])
        if (
            marker == admission.marker(root)
            and re.fullmatch(r"[0-9a-f]{32}", admission.query_id)
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", admission.generation)
            and re.fullmatch(r"[0-9a-f]{64}", admission.sql_sha256)
            and isinstance(admission.username, str)
            and admission.username
        ):
            return admission
    except (KeyError, TypeError, ValueError):
        pass
    return None


def observe_query_finish(keeper, server, marker: str) -> bool:
    """Record a matching QueryFinish observation without releasing the marker."""
    from clickhouse_connect.driver.exceptions import DatabaseError
    from kazoo.exceptions import BadVersionError, NoNodeError

    try:
        keeper.sync(marker)
        data, stat = keeper.get(marker)
    except NoNodeError:
        return False
    try:
        record = json.loads(data)
    except (TypeError, ValueError):
        return False
    admission = read_admission(record, marker, marker.rsplit("/generations/", 1)[0])
    if admission is None:
        return False
    claim = record.get("dispatch_claim")
    if "reader_pin" in record and (
        not isinstance(claim, str) or not re.fullmatch(r"[0-9a-f]{32}", claim)
    ):
        return False

    try:
        rows = server.query(
            "SELECT initial_user, current_database, lower(hex(SHA256(query))), "
            "toUnixTimestamp64Micro(event_time_microseconds), hostname "
            "FROM system.query_log "
            "WHERE is_initial_query AND type = 'QueryFinish' AND query_id = {query_id:String} "
            "LIMIT 2",
            parameters={"query_id": admission.query_id},
        ).result_rows
    except DatabaseError:
        return False
    if len(rows) != 1:
        return False
    user, database, digest, finished_at, hostname = rows[0]
    if (user, database, digest) != (
        admission.username,
        admission.generation,
        admission.sql_sha256,
    ):
        return False

    observed = {"finished_at_us": finished_at, "hostname": hostname}
    if claim is not None:
        observed["dispatch_claim"] = claim
    if "query_finish" in record:
        return record["query_finish"] == observed
    record["query_finish"] = observed

    try:
        keeper.set(
            marker, json.dumps(record, sort_keys=True).encode(), version=stat.version
        )
    except (BadVersionError, NoNodeError):
        return False
    return True
