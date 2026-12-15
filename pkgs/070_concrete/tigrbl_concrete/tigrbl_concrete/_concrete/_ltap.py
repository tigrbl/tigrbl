from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ValidationError
from tigrbl_atoms.atoms.sys.handler_ltap import execute
from tigrbl_core._spec.ltap import ltap_operation, ltap_profile
from tigrbl_ops_ltap import LtapService, ops
from tigrbl_ops_ltap.contracts import (
    GET_SNAPSHOT,
    LIST_AT_SNAPSHOT,
    LIST_SNAPSHOTS,
    READ_AT_SNAPSHOT,
    READ_CHANGES,
    ChangeList,
    ChangePage,
    RowList,
    RowLookup,
    RowPage,
    RowResult,
    Snapshot,
    SnapshotList,
    SnapshotLookup,
    SnapshotPage,
)
from tigrbl_typing.status.exceptions import HTTPException

_OPERATIONS = {
    GET_SNAPSHOT.capability_id: ops.get_snapshot,
    READ_AT_SNAPSHOT.capability_id: ops.read_at_snapshot,
    LIST_AT_SNAPSHOT.capability_id: ops.list_at_snapshot,
    LIST_SNAPSHOTS.capability_id: ops.list_snapshots,
    READ_CHANGES.capability_id: ops.read_changes,
}


def operation_input(schema: type[BaseModel], ctx):
    """Normalize the same coordinates for handlers and app authorization."""
    payload = ctx.get("payload")
    values = (
        payload.model_dump(exclude_unset=True)
        if isinstance(payload, BaseModel)
        else payload
    )
    if values is not None and not isinstance(values, Mapping):
        raise HTTPException(status_code=400, detail="Invalid LTAP request")
    values = dict(values or {})
    carrier = ctx.get("request")
    rest_query = (
        getattr(carrier, "query_params", {})
        if getattr(carrier, "method", None) == "GET"
        else {}
    )
    for source in (rest_query, ctx.get("query_params"), ctx.get("path_params")):
        for key, value in (source or {}).items():
            if key in values and str(values[key]) != str(value):
                raise HTTPException(
                    status_code=400, detail="Conflicting LTAP parameters"
                )
            values[key] = value
    try:
        return schema.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Invalid LTAP request") from exc


def _operation(
    service,
    name,
    namespace,
    alias,
    requirement,
    paths,
    request,
    result,
    table,
    *,
    method="GET",
):
    operation = _OPERATIONS[requirement.capability_id]

    async def handle(ctx):
        payload = operation_input(request, ctx)
        response = await execute(
            operation, service, requirement, payload, ctx.get("auth_context"), table
        )
        return response.model_dump(mode="json")

    return ltap_operation(
        handle,
        name,
        namespace,
        alias,
        requirement,
        paths,
        request,
        result,
        method=method,
    )


def _resource(base, name, namespace, ops):
    profile = ltap_profile(base.__name__.lower(), namespace, ops)
    return type(
        name, (base,), {"TABLE_PROFILE": profile, "__module__": base.__module__}
    )


class LtapTable:
    """Read source rows at a selected snapshot."""

    @classmethod
    def bind(
        cls,
        service: LtapService,
        *,
        table_id: str,
        name: str,
        path: str,
        namespace="ltap",
        expose_changes: bool = False,
    ):
        service.require_table(table_id)
        operations = (
            _operation(
                service,
                name,
                namespace,
                "read",
                READ_AT_SNAPSHOT,
                (path + "/{item_id}",),
                RowLookup,
                RowResult,
                table_id,
            ),
            _operation(
                service,
                name,
                namespace,
                "list",
                LIST_AT_SNAPSHOT,
                (path,),
                RowList,
                RowPage,
                table_id,
            ),
        )
        if expose_changes and service.supports_changes(table_id):
            operations += (
                _operation(
                    service,
                    name,
                    namespace,
                    "read_changes",
                    READ_CHANGES,
                    (path + "/_ops/read_changes",),
                    ChangeList,
                    ChangePage,
                    table_id,
                    method="POST",
                ),
            )
        return _resource(cls, name, namespace, operations)


class SnapshotTable:
    """One metadata record per snapshot of the selected source table."""

    @classmethod
    def bind(cls, service: LtapService, *, name="SnapshotTable", namespace="ltap"):
        root = "/tables/{table_id}/snapshots"
        operations = (
            _operation(
                service,
                name,
                namespace,
                "list",
                LIST_SNAPSHOTS,
                (root,),
                SnapshotList,
                SnapshotPage,
                None,
            ),
            _operation(
                service,
                name,
                namespace,
                "read",
                GET_SNAPSHOT,
                (root + "/{snapshot_id}", root + "/_ops/current"),
                SnapshotLookup,
                Snapshot,
                None,
            ),
        )
        return _resource(cls, name, namespace, operations)
