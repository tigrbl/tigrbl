from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from inspect import isawaitable
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from tigrbl_core._spec.engine_op_capabilities import require_engine_operation

from .contracts import (
    READ_CHANGES,
    REQUIREMENTS,
    AccessScope,
    InvalidScope,
    Provider,
    RowList,
    SelectorConflict,
    SnapshotMissing,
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
    """Resolve table capabilities, caller scope and pinned continuations."""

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

    async def resolve(self, principal, action, table, request):
        scope = self._scope(principal, action, table, request)
        if isawaitable(scope):
            scope = await scope
        if (
            not isinstance(scope, AccessScope)
            or not scope.tenant
            or not scope.principal
        ):
            raise InvalidScope
        handler = self._handlers.get(table, {}).get(action)
        if handler is None:
            raise SnapshotMissing
        return handler, scope

    @property
    def cursors(self):
        return self._cursors

    def continuation(self, request, table, action, scope):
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
            raise SelectorConflict
        return cursor
