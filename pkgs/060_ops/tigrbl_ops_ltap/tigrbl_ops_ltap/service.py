from __future__ import annotations

from asyncio import to_thread
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from inspect import isawaitable
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from tigrbl_core._spec.engine_op_capabilities import require_engine_operation
from tigrbl_typing.status.exceptions import HTTPException

from .contracts import (
    READ_CHANGES,
    REQUIREMENTS,
    AccessScope,
    ChangeList,
    ChangePage,
    Provider,
    ReadBudgetExceeded,
    RowList,
    RowLookup,
    RowPage,
    RowResult,
    SnapshotList,
    SnapshotLookup,
    SnapshotMissing,
    SnapshotPage,
    UnsupportedChangeRange,
    ViewUnavailable,
)


@dataclass(frozen=True)
class Continuation:
    operation: str
    table: str
    scope: AccessScope
    size: int
    identity: str
    pin: str
    after: tuple | int | str
    change_range: tuple[str, str, str] | None = None


class CursorStore:
    """A bounded in-process default store for opaque pagination tokens."""

    def __init__(self, *, ttl: float = 300, capacity: int = 1024):
        if ttl <= 0 or capacity <= 0:
            raise ValueError("Cursor lifetime and capacity must be positive")
        self._ttl = ttl
        self._capacity = capacity
        self._entries: OrderedDict[str, tuple[float, Continuation]] = OrderedDict()
        self._lock = Lock()

    def issue(self, continuation: Continuation) -> str:
        token = token_urlsafe(32)
        now = monotonic()
        with self._lock:
            self._prune(now)
            if len(self._entries) >= self._capacity:
                self._entries.popitem(last=False)
            self._entries[token] = (now + self._ttl, continuation)
        return token

    def get(self, token: str) -> Continuation:
        with self._lock:
            self._prune(monotonic())
            entry = self._entries.get(token)
        if entry is None:
            raise ViewUnavailable
        return entry[1]

    def _prune(self, now: float) -> None:
        while self._entries and next(iter(self._entries.values()))[0] <= now:
            self._entries.popitem(last=False)


class LtapService:
    def __init__(
        self,
        tables: Mapping[str, Provider],
        scope: Callable,
        *,
        cursors: CursorStore | None = None,
    ):
        self._scope = scope
        self._cursors = cursors if cursors is not None else CursorStore()
        self._handlers = {}
        for table, provider in tables.items():
            bindings = provider.operation_bindings()
            self._handlers[table] = {
                item.capability_id: require_engine_operation(bindings, item)
                for item in REQUIREMENTS
            }
            if any(binding.capability.satisfies(READ_CHANGES) for binding in bindings):
                self._handlers[table][READ_CHANGES.capability_id] = (
                    require_engine_operation(bindings, READ_CHANGES)
                )

    def supports_changes(self, table: str) -> bool:
        return READ_CHANGES.capability_id in self._handlers[table]

    def require_table(self, table: str) -> None:
        if table not in self._handlers:
            raise ValueError("LTAP resource requires a configured table provider")

    async def execute(self, requirement, request, ctx, *, table: str | None = None):
        if table is None:
            table = request.table_id
        action = requirement.capability_id
        principal = ctx.get("auth_context")
        if principal is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        scope = self._scope(principal, action, table, request)
        if isawaitable(scope):
            scope = await scope
        if (
            not isinstance(scope, AccessScope)
            or not scope.tenant
            or not scope.principal
        ):
            raise HTTPException(status_code=403, detail="Operation forbidden")

        try:
            handler = self._handlers.get(table, {}).get(action)
            if handler is None:
                raise SnapshotMissing
            if isinstance(request, SnapshotLookup):
                return await to_thread(handler, request.snapshot_id)
            if isinstance(request, RowLookup):
                pinned = await to_thread(
                    handler, request.as_of_snapshot, scope, request.item_id
                )
                if not pinned.rows:
                    raise SnapshotMissing
                return RowResult(snapshot_id=pinned.snapshot_id, item=pinned.rows[0][1])

            cursor = self._continuation(request, table, action, scope)
            if isinstance(request, ChangeList):
                return await self._changes(
                    handler, request, table, action, scope, cursor
                )
            if isinstance(request, SnapshotList):
                return await self._history(
                    handler, request, table, action, scope, cursor
                )
            return await self._rows(handler, request, table, action, scope, cursor)
        except SnapshotMissing as exc:
            if getattr(request, "cursor", None):
                raise HTTPException(
                    status_code=409, detail="Continuation unavailable"
                ) from exc
            raise HTTPException(
                status_code=404, detail="LTAP resource unavailable"
            ) from exc
        except ViewUnavailable as exc:
            raise HTTPException(
                status_code=409, detail="Continuation unavailable"
            ) from exc
        except ReadBudgetExceeded as exc:
            raise HTTPException(
                status_code=503, detail="LTAP read budget exceeded"
            ) from exc
        except UnsupportedChangeRange as exc:
            raise HTTPException(
                status_code=422, detail="Change range is not supported in this mode"
            ) from exc

    def _continuation(self, request, table, action, scope):
        if request.cursor is None:
            return None
        cursor = self._cursors.get(request.cursor)
        if cursor != replace(
            cursor, operation=action, table=table, scope=scope, size=request.page_size
        ):
            raise ViewUnavailable
        if isinstance(request, RowList) and request.as_of_snapshot not in (
            None,
            cursor.pin,
        ):
            raise HTTPException(
                status_code=400, detail="Selector conflicts with continuation"
            )
        return cursor

    async def _history(self, handler, request, table, action, scope, cursor):
        view = await to_thread(handler, cursor.pin if cursor else None)
        if cursor and cursor.identity != view.table_identity:
            raise ViewUnavailable

        def key(snapshot):
            return snapshot.committed_at, snapshot.snapshot_id

        ordered = sorted(view.items, key=key, reverse=True)
        if cursor:
            ordered = [item for item in ordered if key(item) < cursor.after]
        items = ordered[: request.page_size]
        token = None
        if len(ordered) > request.page_size:
            token = self._cursors.issue(
                Continuation(
                    action,
                    table,
                    scope,
                    request.page_size,
                    view.table_identity,
                    view.revision,
                    key(items[-1]),
                )
            )
        return SnapshotPage(items=items, cursor=token)

    async def _rows(self, handler, request, table, action, scope, cursor):
        pin = cursor.pin if cursor else request.as_of_snapshot
        view = await to_thread(
            handler,
            pin,
            scope,
            cursor.after if cursor else None,
            request.page_size + 1,
            cursor.identity if cursor else None,
        )
        if cursor and (cursor.identity, cursor.pin) != (
            view.table_identity,
            view.snapshot_id,
        ):
            raise ViewUnavailable
        items = view.rows[: request.page_size]
        token = None
        if len(view.rows) > request.page_size:
            token = self._cursors.issue(
                Continuation(
                    action,
                    table,
                    scope,
                    request.page_size,
                    view.table_identity,
                    view.snapshot_id,
                    items[-1][0],
                )
            )
        return RowPage(
            snapshot_id=view.snapshot_id, items=[row for _, row in items], cursor=token
        )

    async def _changes(self, handler, request, table, action, scope, cursor):
        change_range = (request.from_snapshot, request.to_snapshot, request.mode)
        if cursor and cursor.change_range != change_range:
            raise ViewUnavailable
        if request.mode != "append_only":
            raise HTTPException(status_code=422, detail="Unsupported change mode")
        view = await to_thread(
            handler,
            request.from_snapshot,
            request.to_snapshot,
            scope,
            cursor.after if cursor else None,
            request.page_size + 1,
            cursor.identity if cursor else None,
        )
        if cursor and view.table_identity != cursor.identity:
            raise ViewUnavailable
        items = view.items[: request.page_size]
        token = None
        if len(view.items) > request.page_size:
            token = self._cursors.issue(
                Continuation(
                    action,
                    table,
                    scope,
                    request.page_size,
                    view.table_identity,
                    request.to_snapshot,
                    items[-1][0],
                    change_range,
                )
            )
        return ChangePage(
            from_snapshot=request.from_snapshot,
            to_snapshot=request.to_snapshot,
            mode=request.mode,
            items=[item for _, item in items],
            cursor=token,
        )
