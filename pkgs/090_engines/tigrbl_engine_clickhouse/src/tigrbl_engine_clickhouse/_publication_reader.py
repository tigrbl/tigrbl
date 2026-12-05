"""Registry-owned ClickHouse generation reads backed by Keeper."""

from __future__ import annotations

from copy import copy
from dataclasses import replace
from threading import RLock
from uuid import uuid4

from tigrbl_base._base import EngineSessionBase
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec

from .session import ClickHouseSession


class PublicationPinError(RuntimeError):
    """The configured generation could not authorize a read."""


def _commit_pin_transaction(transaction):
    for result in transaction.commit():
        if isinstance(result, Exception):
            raise PublicationPinError(
                "ClickHouse publication pin could not authorize a read"
            ) from result


class _GenerationReader(EngineSessionBase):
    _has_transaction_boundary = False

    def __init__(self, engine, keeper, root, open_keeper, expected_generation):
        super().__init__(EngineSessionSpec(read_only=True))
        self._keeper = keeper
        self._open_keeper = open_keeper
        self._completed_markers = set()
        self._lock = RLock()
        self._closed = False
        head = f"{root}/head"
        keeper.sync(head)
        value, revision = keeper.get(head)
        generation = value.decode("ascii")
        if not generation.isidentifier() or not generation.isascii():
            raise PublicationPinError("Invalid ClickHouse publication generation")
        if expected_generation is not None and generation != expected_generation:
            raise PublicationPinError(
                "ClickHouse reader credentials are scoped to a different generation"
            )
        self._generation_path = f"{root}/generations/{generation}"
        self._pin = f"{self._generation_path}/reader-{uuid4().hex}"
        acquire = keeper.transaction()
        acquire.check(head, version=revision.version)
        acquire.create(self._pin, ephemeral=True)
        _commit_pin_transaction(acquire)
        selected = copy(engine)
        selected.database = generation
        selected.kwargs = {**engine.kwargs, "settings": {"readonly": 1}}
        self._session = ClickHouseSession(selected)
        if expected_generation is not None:
            self._check_scoped_grants(selected.username, generation)

    def _check_scoped_grants(self, username, generation):
        try:
            client = self._session.client
            grants = [row[0] for row in client.query("SHOW GRANTS").result_rows]
            if grants != [f"GRANT SELECT ON {generation}.* TO {username}"]:
                raise PublicationPinError(
                    "ClickHouse generation reader requires exactly one generation SELECT grant"
                )
        except BaseException:
            if self._session._client is not None:
                self._session._client.close()
            raise

    def apply_spec(self, spec):
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    async def _tx_begin_impl(self):
        await self._session.begin()

    async def _tx_commit_impl(self):
        await self._session.commit()

    async def _tx_rollback_impl(self):
        await self._session.rollback()

    async def _flush_impl(self):
        await self._session.flush()

    async def _execute_impl(self, stmt):
        if not isinstance(stmt, str):
            raise TypeError("ClickHouse publication readers require a SQL string")
        tokens = stmt.strip().split(None, 1)
        if not tokens or tokens[0].upper() not in {
            "SELECT",
            "WITH",
            "SHOW",
            "DESCRIBE",
            "EXPLAIN",
        }:
            raise ValueError("ClickHouse publication readers require a read query")

        from kazoo.exceptions import KazooException

        with self._lock:
            if self._closed:
                raise PublicationPinError("ClickHouse publication reader is closed")
            marker = f"{self._generation_path}/operation-{uuid4().hex}"
            admit = self._keeper.transaction()
            admit.check(self._pin, version=0)
            # The persistent marker survives Keeper session expiry and blocks
            # retirement while ClickHouse completion is uncertain.
            admit.create(marker)
            try:
                _commit_pin_transaction(admit)
            except KazooException as exc:
                raise PublicationPinError(
                    "ClickHouse publication pin could not authorize a read"
                ) from exc
            result = await self._session.execute(stmt)
            try:
                self._keeper.delete(marker)
            except KazooException:
                self._completed_markers.add(marker)
            return result

    def _recover_completed_markers(self):
        from kazoo.exceptions import KazooException, NoNodeError
        from kazoo.handlers.threading import KazooTimeoutError

        if not self._completed_markers:
            return
        try:
            keeper = self._open_keeper()
        except (KazooException, KazooTimeoutError):
            return
        try:
            for marker in tuple(self._completed_markers):
                try:
                    keeper.delete(marker)
                except NoNodeError:
                    pass
                except KazooException:
                    continue
                self._completed_markers.remove(marker)
        finally:
            keeper.stop()
            keeper.close()

    async def _close_impl(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                await self._session.close()
            finally:
                self._keeper.stop()
                self._keeper.close()
                self._recover_completed_markers()


def publication_reader(engine, mapping):
    hosts = mapping.get("publication_keeper_hosts")
    root = mapping.get("publication_keeper_path")
    expected_generation = mapping.get("publication_reader_generation")
    if hosts is None and root is None and expected_generation is None:
        return None
    if (
        not isinstance(hosts, str)
        or not hosts
        or not isinstance(root, str)
        or not root.startswith("/")
        or root == "/"
        or root.endswith("/")
        or engine.url
    ):
        raise ValueError(
            "ClickHouse publication reads require Keeper hosts, a catalog path, and a mapped HTTP endpoint"
        )

    if expected_generation is not None and (
        not isinstance(expected_generation, str)
        or not expected_generation.isascii()
        or not expected_generation.isidentifier()
    ):
        raise ValueError(
            "ClickHouse publication reader generation must be an ASCII identifier"
        )

    from kazoo.client import KazooClient
    from kazoo.retry import KazooRetry

    def open_keeper():
        keeper = KazooClient(
            hosts=hosts,
            timeout=5,
            command_retry=KazooRetry(max_tries=1),
        )
        try:
            keeper.start(timeout=5)
        except BaseException:
            keeper.stop()
            keeper.close()
            raise
        return keeper

    def open_session():
        keeper = open_keeper()
        try:
            return _GenerationReader(
                engine, keeper, root, open_keeper, expected_generation
            )
        except BaseException:
            keeper.stop()
            keeper.close()
            raise

    return open_session
