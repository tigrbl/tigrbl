"""Single-dispatch transport for a generation-scoped ClickHouse account."""

from __future__ import annotations

import json
import re
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlencode
from uuid import uuid4

from ._completion_evidence import ReadAdmission, read_admission


class DispatchRejected(RuntimeError):
    """Keeper did not grant this request permission to send SQL."""


class ReadDispatcher:
    """Use a private generation account and a direct, non-retrying HTTP connection."""

    def __init__(
        self, keeper, root, host, port, generation, username, password, *, secure=True
    ):
        self.keeper = keeper
        self.root = root
        self.host = host
        self.port = port
        self.generation = generation
        self.username = username
        self.password = password
        self.secure = secure

    def _claim(self, marker, sql):
        from kazoo.exceptions import KazooException

        try:
            self.keeper.sync(marker)
            payload, stat = self.keeper.get(marker)
            record = json.loads(payload)
            admission = read_admission(record, marker, self.root)
            pin = record.get("reader_pin")
            prefix = f"{self.root}/generations/{self.generation}/reader-"
            if (
                admission is None
                or admission.generation != self.generation
                or admission.username != self.username
                or admission.sql_sha256 != sha256(sql.encode()).hexdigest()
                or not isinstance(pin, str)
                or not pin.startswith(prefix)
                or not re.fullmatch(r"[0-9a-f]{32}", pin.removeprefix(prefix))
                or "dispatch_claim" in record
                or "query_finish" in record
            ):
                raise DispatchRejected("ClickHouse read could not claim its admission")

            record["dispatch_claim"] = uuid4().hex
            claim = self.keeper.transaction()
            claim.check(pin, version=0)
            claim.set_data(
                marker,
                json.dumps(record, sort_keys=True).encode(),
                version=stat.version,
            )
            if any(isinstance(result, Exception) for result in claim.commit()):
                raise DispatchRejected("ClickHouse read could not claim its admission")
        except (KazooException, ValueError, TypeError) as error:
            raise DispatchRejected(
                "ClickHouse read could not claim its admission"
            ) from error
        return admission

    def _open_request(self, admission: ReadAdmission, sql: str):
        transport = HTTPSConnection if self.secure else HTTPConnection
        http = transport(self.host, self.port, timeout=10)
        path = "/?" + urlencode(
            {
                "database": admission.generation,
                "query_id": admission.query_id,
                "default_format": "JSONCompact",
                "wait_end_of_query": 1,
            }
        )
        try:
            http.request(
                "POST",
                path,
                body=sql.encode(),
                headers={
                    "Content-Type": "text/plain; charset=utf-8",
                    "X-ClickHouse-User": self.username,
                    "X-ClickHouse-Key": self.password,
                },
            )
        except BaseException:
            http.close()
            raise
        return http

    def dispatch(self, marker: str, sql: str) -> list[tuple]:
        """Claim once and send once. A lost response leaves the claim intact."""
        admission = self._claim(marker, sql)
        with closing(self._open_request(admission, sql)) as http:
            with http.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError(
                        f"ClickHouse dispatch failed with HTTP {response.status}"
                    )
                result = json.load(response)
        return [tuple(row) for row in result["data"]]
