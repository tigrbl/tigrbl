"""Read-only Redis publication sessions."""

from __future__ import annotations

from asyncio import to_thread
from dataclasses import replace

from tigrbl_core._spec.engine_session_spec import EngineSessionSpec

from .redis import RedisMigrationProvider, RedisPublication


class _PublicationSession:
    def __init__(self, provider: RedisMigrationProvider):
        super().__init__(EngineSessionSpec(read_only=True))
        self._provider = provider
        self._snapshot: dict[bytes, bytes] | None = None

    def apply_spec(self, spec: EngineSessionSpec | None) -> None:
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    async def _pin(self) -> dict[bytes, bytes]:
        if self._snapshot is None:
            snapshot = await to_thread(self._provider.snapshot)
            if self._snapshot is None:
                self._snapshot = snapshot
        return self._snapshot

    async def _tx_begin_impl(self) -> None:
        await self._pin()

    async def _tx_commit_impl(self) -> None:
        pass

    async def _tx_rollback_impl(self) -> None:
        pass

    def _add_impl(self, obj):
        raise RuntimeError("write attempted in a read-only Redis publication")

    async def _delete_impl(self, obj):
        raise RuntimeError("write attempted in a read-only Redis publication")

    async def _flush_impl(self) -> None:
        pass

    async def _refresh_impl(self, obj) -> None:
        pass

    async def _get_impl(self, model, ident):
        if isinstance(ident, str):
            ident = ident.encode()
        if not isinstance(ident, bytes):
            raise TypeError("published Redis keys must be str or bytes")
        return (await self._pin()).get(ident)

    async def _execute_impl(self, stmt):
        if (
            isinstance(stmt, (tuple, list))
            and len(stmt) == 2
            and str(stmt[0]).upper() == "GET"
        ):
            return await self._get_impl(None, stmt[1])
        raise ValueError("Redis publication sessions only support GET")

    async def _close_impl(self) -> None:
        self._snapshot = None


def build_reader(engine, mapping, dsn, session_base):
    provider = RedisPublication.from_config(mapping, dsn).provider()

    class SnapshotSession(_PublicationSession, session_base):
        pass

    return engine, lambda: SnapshotSession(provider)
