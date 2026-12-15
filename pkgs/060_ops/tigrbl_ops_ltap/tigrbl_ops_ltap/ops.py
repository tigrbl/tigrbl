"""Snapshot operations over validated provider bindings."""

from asyncio import to_thread

from .contracts import (
    ChangePage,
    RowPage,
    RowResult,
    SnapshotMissing,
    SnapshotPage,
    UnsupportedChangeRange,
    ViewUnavailable,
)
from .service import Continuation


async def get_snapshot(handler, request):
    return await to_thread(handler, request.snapshot_id)


async def read_at_snapshot(handler, request, scope):
    pinned = await to_thread(handler, request.as_of_snapshot, scope, request.item_id)
    if not pinned.rows:
        raise SnapshotMissing
    return RowResult(snapshot_id=pinned.snapshot_id, item=pinned.rows[0][1])


async def list_snapshots(cursors, handler, request, table, action, scope, cursor):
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
        token = cursors.issue(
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


async def list_at_snapshot(cursors, handler, request, table, action, scope, cursor):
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
        token = cursors.issue(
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


async def read_changes(cursors, handler, request, table, action, scope, cursor):
    change_range = (request.from_snapshot, request.to_snapshot, request.mode)
    if cursor and cursor.change_range != change_range:
        raise ViewUnavailable
    if request.mode != "append_only":
        raise UnsupportedChangeRange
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
        token = cursors.issue(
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
