"""Dispatch snapshot operations through the custom handler without ORM CRUD."""

from tigrbl_core._spec.ltap import (
    GET_SNAPSHOT,
    READ_AT_SNAPSHOT,
    InvalidScope,
    ReadBudgetExceeded,
    SelectorConflict,
    SnapshotMissing,
    UnsupportedChangeRange,
    ViewUnavailable,
)
from tigrbl_typing.status.exceptions import HTTPException


async def execute(operation, service, requirement, request, principal, table):
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if table is None:
        table = request.table_id
    action = requirement.capability_id
    try:
        handler, scope = await service.resolve(principal, action, table, request)
        if requirement == GET_SNAPSHOT:
            return await operation(handler, request)
        if requirement == READ_AT_SNAPSHOT:
            return await operation(handler, request, scope)
        cursor = service.continuation(request, table, action, scope)
        return await operation(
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
