"""Versioned Redis migration publication over a single authoritative catalog."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
import re
from sqlite3 import Connection
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from urllib.parse import urlparse
from uuid import uuid4

from redis import Redis
from redis.exceptions import RedisError

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tigrbl_migrations import SQLiteMigrationProvider
from tigrbl_migrations.artifact import table_rows
from tigrbl_migrations.errors import LockError

# Scripts use the namespace's hash slot and compare ownership before mutation.
_RENEW = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
"""
_RELEASE = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('DEL', KEYS[1])
"""
_PUBLISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if (redis.call('HGET', KEYS[2], 'generation') or '') ~= ARGV[2] then
    return 0
end
redis.call('HSET', KEYS[2], 'generation', ARGV[3], 'table', ARGV[4], 'image', ARGV[5])
return 1
"""
_MAX_IMAGE_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class RedisPublication:
    url: str = field(repr=False)
    namespace: str
    table: str

    @classmethod
    def from_config(
        cls, mapping: Mapping, dsn: str | None = None
    ) -> RedisPublication | None:
        namespace = mapping.get("publication_namespace")
        if namespace is None:
            if mapping.get("publication_table") is not None:
                raise ValueError("publication_table requires publication_namespace")
            return None
        if not isinstance(namespace, str) or not re.fullmatch(
            r"[A-Za-z0-9:_-]{1,100}", namespace
        ):
            raise ValueError(
                "publication_namespace must be 1–100 letters, digits, colons, underscores or hyphens"
            )
        url = dsn or mapping.get("url") or mapping.get("dsn")
        if not isinstance(url, str):
            raise ValueError(
                "Redis publication requires an explicit redis:// or rediss:// URL"
            )
        parsed = urlparse(url)
        if (
            parsed.scheme not in {"redis", "rediss"}
            or not parsed.hostname
            or parsed.query
        ):
            raise ValueError(
                "Redis publication requires a redis:// or rediss:// URL without query options"
            )
        table = mapping.get("publication_table", "records")
        if (
            not isinstance(table, str)
            or not table
            or "\x00" in table
            or table.lower().startswith(("sqlite_", "tigrbl_"))
        ):
            raise ValueError("Redis publication requires an application table")
        return cls(url, namespace, table)

    def provider(self) -> RedisMigrationProvider:
        return RedisMigrationProvider(self)

    def connect(self) -> Redis:
        return Redis.from_url(
            self.url,
            socket_timeout=2,
            socket_connect_timeout=2,
            decode_responses=False,
        )


def migration_capabilities(*, spec):
    try:
        publication = RedisPublication.from_config(spec.mapping or {}, spec.dsn)
    except ValueError:
        publication = None
    if publication is None:
        return MigrationCapabilities()
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="versioned",
    )


def migration_provider(*, spec):
    publication = RedisPublication.from_config(spec.mapping or {}, spec.dsn)
    if publication is None:
        raise ValueError("redis migrations require an explicit publication_namespace")
    return publication.provider()


@contextmanager
def _catalog(image: bytes | None) -> Iterator[SQLiteMigrationProvider]:
    with TemporaryDirectory(prefix="tigrbl-redis-migration-") as directory:
        path = Path(directory) / "catalog.sqlite"
        if image is not None:
            path.write_bytes(image)
        yield SQLiteMigrationProvider(path)


class RedisMigrationProvider:
    """Commit a staged SQLite schema, application data and ledger together in Redis."""

    _lease_ms = 15_000
    _lock_timeout = 5.0

    def __init__(self, publication: RedisPublication):
        self.publication = publication
        prefix = "{tigrbl:migrations:" + publication.namespace + "}"
        self.state_key = prefix + ":state"
        self.lock_key = prefix + ":lock"

    def _state(self, client: Redis) -> tuple[bytes, bytes | None]:
        generation, table, image = client.hmget(
            self.state_key, ["generation", "table", "image"]
        )
        if generation is None and table is None and image is None:
            return b"", None
        if table != self.publication.table.encode():
            raise ValueError(
                "Redis namespace is bound to a different publication table"
            )
        if not generation or not image or len(image) > _MAX_IMAGE_BYTES:
            raise ValueError(
                "Redis publication catalog is incomplete or exceeds its size limit"
            )
        return generation, image

    @contextmanager
    def _lease(self, client: Redis):
        token = uuid4().hex
        deadline = monotonic() + self._lock_timeout
        stop = Event()
        while not client.set(self.lock_key, token, nx=True, px=self._lease_ms):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise LockError("Redis migration publication is locked")
            stop.wait(min(0.05, remaining))
        lost = Event()

        def renew():
            while not stop.wait(self._lease_ms / 3000):
                try:
                    if client.eval(_RENEW, 1, self.lock_key, token, self._lease_ms):
                        continue
                except RedisError:
                    pass
                lost.set()
                return

        heartbeat = Thread(
            target=renew, name="tigrbl-redis-migration-lease", daemon=True
        )
        try:
            heartbeat.start()
            yield token, lost
        finally:
            stop.set()
            if heartbeat.ident is not None:
                heartbeat.join()
            with suppress(RedisError):
                client.eval(_RELEASE, 1, self.lock_key, token)

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.publication.connect() as client, self._lease(client) as (token, lost):
            generation, image = self._state(client)
            with _catalog(image) as local:
                with local.transaction() as db:
                    yield db
                    pages = db.execute("PRAGMA page_count").fetchone()[0]
                    page_size = db.execute("PRAGMA page_size").fetchone()[0]
                    if pages * page_size > _MAX_IMAGE_BYTES:
                        raise ValueError(
                            "Redis publication exceeds the 32 MiB catalog limit"
                        )
                    self._rows(db)
                path = Path(local.path)
                if path.stat().st_size > _MAX_IMAGE_BYTES:
                    raise ValueError(
                        "Redis publication exceeds the 32 MiB catalog limit"
                    )
                if lost.is_set() or not client.eval(
                    _PUBLISH,
                    2,
                    self.lock_key,
                    self.state_key,
                    token,
                    generation,
                    uuid4().hex,
                    self.publication.table,
                    path.read_bytes(),
                ):
                    raise LockError(
                        "Redis migration publication lost its lock or generation"
                    )

    @contextmanager
    def inspect(self) -> Iterator[tuple[Connection | None, tuple[str, ...]]]:
        with self.publication.connect() as client:
            _, image = self._state(client)
        with _catalog(image) as local, local.inspect() as (db, tables):
            yield db, tuple(tables)

    def _rows(self, db: Connection) -> dict[bytes, bytes]:
        table = self.publication.table
        found = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ? COLLATE NOCASE",
            (table,),
        ).fetchone()
        if found is None:
            return {}
        columns, cursor = table_rows(db, found[0])
        if not {"key", "value"}.issubset(columns):
            raise ValueError("Redis publication table requires key and value columns")
        key_col, value_col = columns.index("key"), columns.index("value")
        rows = {}
        for row in cursor:
            key, value = row[key_col], row[value_col]
            if not isinstance(key, str) or not isinstance(value, (str, bytes)):
                raise ValueError(
                    "Redis publication requires text keys and text or binary values"
                )
            encoded_key = key.encode()
            if encoded_key in rows:
                raise ValueError("Redis publication requires unique keys")
            rows[encoded_key] = value.encode() if isinstance(value, str) else value
        return rows

    def snapshot(self) -> dict[bytes, bytes]:
        with self.inspect() as (db, _):
            return {} if db is None else self._rows(db)
