"""Capability requirements and profile factories for catalog-backed reads."""

from collections.abc import Callable

from .binding_spec import HttpJsonRpcBindingSpec, HttpRestBindingSpec
from .engine_op_capabilities import EngineOpRequirement
from .op_spec import OpSpec
from .operation_security import OperationSecurity
from .table_profile_spec import TableProfileSpec

LIST_SNAPSHOTS = EngineOpRequirement(
    "ltap.list_snapshots", "1.0.0", ("immutable_history",)
)
GET_SNAPSHOT = EngineOpRequirement("ltap.get_snapshot", "1.0.0")
READ_AT_SNAPSHOT = EngineOpRequirement(
    "ltap.read_at_snapshot", "1.0.0", ("row_policy",)
)
LIST_AT_SNAPSHOT = EngineOpRequirement(
    "ltap.list_at_snapshot", "1.0.0", ("stable_key_order", "row_policy")
)
REQUIREMENTS = (LIST_SNAPSHOTS, GET_SNAPSHOT, READ_AT_SNAPSHOT, LIST_AT_SNAPSHOT)

READ_CHANGES = EngineOpRequirement(
    "ltap.read_changes", "1.0.0", ("append_only", "pinned_range", "row_policy")
)


def ltap_operation(
    handler: Callable,
    name: str,
    namespace: str,
    alias: str,
    requirement: EngineOpRequirement,
    paths: tuple[str, ...],
    request: type,
    result: type,
    *,
    method: str = "GET",
) -> OpSpec:
    bindings = tuple(
        HttpRestBindingSpec("http.rest", (method,), path) for path in paths
    )
    return OpSpec(
        alias=alias,
        target="custom",
        handler=handler,
        arity="collection",
        tx_scope="none",
        persist="skip",
        request_model=request,
        response_model=result,
        security=OperationSecurity(f"{namespace}.{name.lower()}.{alias}", "ltap_table"),
        engine_requirements=(requirement,),
        bindings=(*bindings, HttpJsonRpcBindingSpec("http.jsonrpc", f"{name}.{alias}")),
    )


def ltap_profile(
    kind: str, namespace: str, ops: tuple[OpSpec, ...]
) -> TableProfileSpec:
    return TableProfileSpec(
        kind=f"{namespace}.{kind}",
        namespace=namespace,
        custom=True,
        role="concrete",
        docs_exposure="declared",
        runtime_exposure="declared",
        ops=ops,
    )


class SnapshotMissing(Exception):
    """The requested snapshot, table or row is unavailable."""


class ViewUnavailable(Exception):
    """The provider cannot honor a pinned continuation."""


class ReadBudgetExceeded(Exception):
    """A bounded read could not finish."""


class UnsupportedChangeRange(Exception):
    """The range cannot be represented in the selected change mode."""


class SelectorConflict(Exception):
    """A selector disagrees with the pinned continuation."""


class InvalidScope(Exception):
    """The policy did not issue a usable access scope."""
