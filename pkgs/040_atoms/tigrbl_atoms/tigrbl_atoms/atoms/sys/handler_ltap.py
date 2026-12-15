"""Dispatch snapshot operations through the custom handler without ORM CRUD."""

import tigrbl_ops_ltap as ops
from tigrbl_core._spec.ltap import (
    GET_SNAPSHOT,
    LIST_AT_SNAPSHOT,
    LIST_SNAPSHOTS,
    READ_AT_SNAPSHOT,
    READ_CHANGES,
)
from tigrbl_ops_ltap.contracts import (
    InvalidScope,
    ReadBudgetExceeded,
    SelectorConflict,
    SnapshotMissing,
    UnsupportedChangeRange,
    ViewUnavailable,
)
from tigrbl_typing.status.exceptions import HTTPException

_PAGED = {
    LIST_AT_SNAPSHOT.capability_id: ops.list_at_snapshot,
    LIST_SNAPSHOTS.capability_id: ops.list_snapshots,
    READ_CHANGES.capability_id: ops.read_changes,
}


async def execute(service, requirement, request, principal, table):
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if table is None:
        table = request.table_id
    action = requirement.capability_id
    try:
        handler, scope = await service.resolve(principal, action, table, request)
        if requirement == GET_SNAPSHOT:
            return await ops.get_snapshot(handler, request)
        if requirement == READ_AT_SNAPSHOT:
            return await ops.read_at_snapshot(handler, request, scope)
        cursor = service.continuation(request, table, action, scope)
        return await _PAGED[action](
            service.cursors, handler, request, table, action, scope, cursor
        )
    except InvalidScope as exc:
        raise HTTPException(status_code=403, detail="Operation forbidden") from exc
    except SelectorConflict as exc:
        raise HTTPException(
            status_code=400, detail="Selector conflicts with continuation"
        ) from exc
    except SnapshotMissing as exc:
        if getattr(request, "cursor", None):
            raise HTTPException(
                status_code=409, detail="Continuation unavailable"
            ) from exc
        raise HTTPException(
            status_code=404, detail="LTAP resource unavailable"
        ) from exc
    except ViewUnavailable as exc:
        raise HTTPException(status_code=409, detail="Continuation unavailable") from exc
    except ReadBudgetExceeded as exc:
        raise HTTPException(
            status_code=503, detail="LTAP read budget exceeded"
        ) from exc
    except UnsupportedChangeRange as exc:
        raise HTTPException(
            status_code=422, detail="Change range is not supported in this mode"
        ) from exc
