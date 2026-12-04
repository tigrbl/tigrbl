from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable

import pandas as pd

try:
    from tigrbl_base._base import EngineSessionBase
except Exception:
    from tigrbl_engine_pandas.session import EngineSessionBase

try:
    from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
except Exception:
    from tigrbl_engine_pandas.session import EngineSessionSpec

from tigrbl_engine_pandas.session import TransactionalDataFrameSession

if TYPE_CHECKING:
    from .engine import CsvEngine


class CsvSession(EngineSessionBase):
    """Tigrbl first-class session for a single CSV-backed table database."""

    def __init__(self, engine: "CsvEngine") -> None:
        spec = (
            EngineSessionSpec(read_only=True)
            if engine.path is None
            else EngineSessionSpec()
        )
        super().__init__(spec)
        self._engine = engine
        self._inner = TransactionalDataFrameSession(engine.catalog, spec=spec)

    def table(self, name: str | None = None) -> pd.DataFrame:
        key = name or self._engine.table
        return self._engine.catalog.get_live(key)

    def query(self, expression: str, *, table: str | None = None) -> pd.DataFrame:
        return self.table(table).query(expression)

    def apply_spec(self, spec: EngineSessionSpec | None) -> None:
        if self._engine.path is None:
            spec = replace(spec or EngineSessionSpec(), read_only=True)
        super().apply_spec(spec)
        self._inner.apply_spec(spec)

    async def _tx_begin_impl(self) -> None:
        await self._inner._tx_begin_impl()

    async def _tx_commit_impl(self) -> None:
        await self._inner._tx_commit_impl()

    async def _tx_rollback_impl(self) -> None:
        await self._inner._tx_rollback_impl()

    def _add_impl(self, obj: Any) -> Any:
        return self._inner._add_impl(obj)

    async def _delete_impl(self, obj: Any) -> None:
        await self._inner._delete_impl(obj)

    async def _flush_impl(self) -> None:
        await self._inner._flush_impl()

    async def _refresh_impl(self, obj: Any) -> None:
        await self._inner._refresh_impl(obj)

    async def _get_impl(self, model: type, ident: Any) -> Any | None:
        return await self._inner._get_impl(model, ident)

    async def _execute_impl(self, stmt: Any) -> Any:
        if self._engine.path is None and "delete" in type(stmt).__name__.lower():
            raise RuntimeError("write attempted in read-only CSV publication")
        return await self._inner._execute_impl(stmt)

    async def _close_impl(self) -> None:
        await self._inner._close_impl()

    async def run_sync(self, fn: Callable[[Any], Any]) -> Any:
        return await self._inner.run_sync(fn)

    async def begin(self) -> None:
        await self._tx_begin_impl()

    async def commit(self) -> None:
        await self._tx_commit_impl()

    async def rollback(self) -> None:
        await self._tx_rollback_impl()

    async def flush(self) -> None:
        await self._flush_impl()

    async def refresh(self, obj: Any) -> None:
        await self._refresh_impl(obj)

    async def get(self, model: type, ident: Any) -> Any | None:
        return await self._get_impl(model, ident)

    async def execute(self, stmt: Any) -> Any:
        return await self._execute_impl(stmt)

    async def close(self) -> None:
        await self._close_impl()
