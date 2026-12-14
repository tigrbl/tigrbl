from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ValidationError
from tigrbl_core._spec import (
    HttpJsonRpcBindingSpec,
    HttpRestBindingSpec,
    OpSpec,
    TableProfileSpec,
)
from tigrbl_core._spec.operation_security import OperationSecurity
from tigrbl_typing.status.exceptions import HTTPException

from .contracts import (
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
from .service import LtapService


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
    async def handle(ctx):
        payload = operation_input(request, ctx)
        response = await service.execute(requirement, payload, ctx, table=table)
        return response.model_dump(mode="json")

    bindings = tuple(
        HttpRestBindingSpec("http.rest", (method,), path) for path in paths
    )
    return OpSpec(
        alias=alias,
        target="custom",
        handler=handle,
        arity="collection",
        tx_scope="none",
        persist="skip",
        request_model=request,
        response_model=result,
        security=OperationSecurity(f"{namespace}.{name.lower()}.{alias}", "ltap_table"),
        engine_requirements=(requirement,),
        bindings=(*bindings, HttpJsonRpcBindingSpec("http.jsonrpc", f"{name}.{alias}")),
    )


def _resource(base, name, namespace, ops):
    profile = TableProfileSpec(
        kind=f"{namespace}.{base.__name__.lower()}",
        namespace=namespace,
        custom=True,
        role="concrete",
        docs_exposure="declared",
        runtime_exposure="declared",
        ops=ops,
    )
    return type(
        name, (base,), {"TABLE_PROFILE": profile, "__module__": base.__module__}
    )


class LtapTable:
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


class TableSnapshot:
    @classmethod
    def bind(cls, service: LtapService, *, name="TableSnapshot", namespace="ltap"):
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
