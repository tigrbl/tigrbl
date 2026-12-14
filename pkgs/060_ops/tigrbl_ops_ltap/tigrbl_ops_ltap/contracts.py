from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from tigrbl_core._spec.engine_op_capabilities import (
    EngineOpBinding,
    EngineOpRequirement,
)
from tigrbl_core._spec.engine_spec import EngineSpec

Key = int | str
Selector = Annotated[str, Field(min_length=1, max_length=128)]
PageSize = Annotated[int, Field(ge=1, le=100)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SnapshotLookup(Request):
    table_id: Selector
    snapshot_id: Selector | None = None


class SnapshotList(Request):
    table_id: Selector
    page_size: PageSize = 50
    cursor: Selector | None = None


class RowLookup(Request):
    item_id: Selector
    as_of_snapshot: Selector | None = None


class RowList(Request):
    as_of_snapshot: Selector | None = None
    page_size: PageSize = 50
    cursor: Selector | None = None


class ChangeList(Request):
    from_snapshot: Selector
    to_snapshot: Selector
    mode: Selector
    page_size: PageSize = 50
    cursor: Selector | None = None


class Snapshot(BaseModel):
    snapshot_id: str
    committed_at: datetime
    parent_snapshot_id: str | None = None


class SnapshotPage(BaseModel):
    items: list[Snapshot]
    cursor: str | None = None


class RowResult(BaseModel):
    snapshot_id: str
    item: dict[str, JsonValue]


class RowPage(BaseModel):
    snapshot_id: str | None
    items: list[dict[str, JsonValue]]
    cursor: str | None = None


class Change(BaseModel):
    snapshot_id: str
    operation: Literal["insert"] = "insert"
    item: dict[str, JsonValue]


class ChangePage(BaseModel):
    from_snapshot: str
    to_snapshot: str
    mode: str
    items: list[Change]
    cursor: str | None = None


@dataclass(frozen=True)
class AccessScope:
    """Server-issued scope. Equalities and columns are the complete row policy."""

    tenant: str
    principal: str
    columns: tuple[str, ...] = ()
    equalities: tuple[tuple[str, Key], ...] = ()


@dataclass(frozen=True)
class HistoryView:
    table_identity: str
    revision: str
    items: tuple[Snapshot, ...]


@dataclass(frozen=True)
class PinnedRows:
    table_identity: str
    snapshot_id: str | None
    rows: tuple[tuple[Key, dict[str, JsonValue]], ...]


@dataclass(frozen=True)
class PinnedChanges:
    table_identity: str
    items: tuple[tuple[tuple[str, Key], Change], ...]


class Provider(Protocol):
    def operation_bindings(self) -> tuple[EngineOpBinding, ...]: ...


@dataclass(frozen=True)
class RegisteredTableProvider:
    engine: EngineSpec
    table: str

    def operation_bindings(self) -> tuple[EngineOpBinding, ...]:
        return self.engine.operation_bindings(table=self.table)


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


class SnapshotMissing(Exception):
    """The requested snapshot, table or row is unavailable."""


class ViewUnavailable(Exception):
    """The provider cannot honor a pinned continuation."""


class ReadBudgetExceeded(Exception):
    """A bounded read could not finish."""


class UnsupportedChangeRange(Exception):
    """The range cannot be represented in the selected change mode."""
