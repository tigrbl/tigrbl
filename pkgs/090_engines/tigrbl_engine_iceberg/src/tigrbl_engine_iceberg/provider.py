from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timezone
from heapq import nsmallest
from itertools import pairwise
from typing import Any

from pydantic_core import to_jsonable_python
from pyiceberg.catalog import Catalog
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.expressions import AlwaysTrue, And, EqualTo, GreaterThan
from pyiceberg.table import StaticTable, Table
from pyiceberg.table.snapshots import Operation
from pyiceberg.types import IntegerType, LongType, StringType
from tigrbl_core._spec.engine_op_capabilities import EngineOpBinding, EngineOpCapability
from tigrbl_ops_ltap.contracts import (
    GET_SNAPSHOT,
    LIST_AT_SNAPSHOT,
    LIST_SNAPSHOTS,
    READ_AT_SNAPSHOT,
    READ_CHANGES,
    AccessScope,
    Change,
    HistoryView,
    PinnedRows,
    PinnedChanges,
    ReadBudgetExceeded,
    Snapshot,
    SnapshotMissing,
    UnsupportedChangeRange,
    ViewUnavailable,
)


class IcebergReadProvider:
    """One authorized configuration target backed by an Iceberg catalog."""

    def __init__(
        self,
        catalog: Catalog | Callable[[], Catalog],
        identifier: str,
        *,
        row_key: str,
        field_ids: Mapping[str, int],
        file_io: Mapping[str, str] | None = None,
        max_scan_rows: int = 100_000,
    ):
        if row_key not in field_ids or max_scan_rows <= 0:
            raise ValueError(
                "Iceberg requires a declared row key and positive scan budget"
            )
        self._catalog = catalog
        self._identifier = identifier
        self._row_key = row_key
        self._field_ids = dict(field_ids)
        self._file_io = dict(file_io or {})
        self._max_scan_rows = max_scan_rows

    def operation_bindings(self) -> tuple[EngineOpBinding, ...]:
        return tuple(
            EngineOpBinding(
                EngineOpCapability(
                    spec.capability_id, spec.contract_version, spec.guarantees
                ),
                handler,
            )
            for spec, handler in (
                (LIST_SNAPSHOTS, self.history),
                (GET_SNAPSHOT, self.snapshot),
                (READ_AT_SNAPSHOT, self.read),
                (LIST_AT_SNAPSHOT, self.rows),
                (READ_CHANGES, self.changes),
            )
        )

    def _load(self) -> Table:
        try:
            catalog = self._catalog() if callable(self._catalog) else self._catalog
            return catalog.load_table(self._identifier)
        except NoSuchTableError as exc:
            raise SnapshotMissing from exc

    @staticmethod
    def _summary(snapshot) -> Snapshot:
        return Snapshot(
            snapshot_id=str(snapshot.snapshot_id),
            committed_at=datetime.fromtimestamp(
                snapshot.timestamp_ms / 1000, tz=timezone.utc
            ),
            parent_snapshot_id=(
                str(snapshot.parent_snapshot_id)
                if snapshot.parent_snapshot_id is not None
                else None
            ),
        )

    @staticmethod
    def _resolve_snapshot(table: Table, selector: str | None):
        if selector is None:
            return table.current_snapshot()
        if not selector.isascii() or not selector.isdigit() or len(selector) > 19:
            raise SnapshotMissing
        snapshot = table.snapshot_by_id(int(selector))
        if snapshot is None or str(snapshot.snapshot_id) != selector:
            raise SnapshotMissing
        return snapshot

    def history(self, revision: str | None) -> HistoryView:
        current = self._load()
        pinned = current
        if revision is not None and revision != current.metadata_location:
            try:
                pinned = StaticTable.from_metadata(revision, self._file_io)
            except FileNotFoundError as exc:
                raise ViewUnavailable from exc
            current_ids = {snapshot.snapshot_id for snapshot in current.snapshots()}
            if pinned.metadata.table_uuid != current.metadata.table_uuid or any(
                snapshot.snapshot_id not in current_ids
                for snapshot in pinned.snapshots()
            ):
                raise ViewUnavailable
        return HistoryView(
            str(pinned.metadata.table_uuid),
            pinned.metadata_location,
            tuple(self._summary(snapshot) for snapshot in pinned.snapshots()),
        )

    def snapshot(self, selector: str | None) -> Snapshot:
        snapshot = self._resolve_snapshot(self._load(), selector)
        if snapshot is None:
            raise SnapshotMissing
        return self._summary(snapshot)

    def read(
        self, selector: str | None, scope: AccessScope, item_id: str
    ) -> PinnedRows:
        table = self._load()
        snapshot = self._resolve_snapshot(table, selector)
        if snapshot is None:
            raise SnapshotMissing
        key_type, projection, predicate = self._projection(table, snapshot, scope)
        if key_type is int:
            try:
                parsed = int(item_id)
            except ValueError as exc:
                raise SnapshotMissing from exc
            if item_id != str(parsed):
                raise SnapshotMissing
            item_id = parsed
        predicate = And(predicate, EqualTo(self._row_key, item_id))
        rows = tuple(self._matching(table, snapshot, projection, predicate, scope))
        if len(rows) > 1:
            raise ViewUnavailable
        return PinnedRows(
            str(table.metadata.table_uuid), str(snapshot.snapshot_id), rows
        )

    def rows(
        self,
        selector: str | None,
        scope: AccessScope,
        after: int | str | None,
        size: int,
        expected_identity: str | None = None,
    ) -> PinnedRows:
        table = self._load()
        identity = str(table.metadata.table_uuid)
        if expected_identity is not None and identity != expected_identity:
            raise ViewUnavailable
        snapshot = self._resolve_snapshot(table, selector)
        if snapshot is None:
            return PinnedRows(identity, None, ())
        key_type, projection, predicate = self._projection(table, snapshot, scope)
        if after is not None:
            if type(after) is not key_type:
                raise ViewUnavailable
            predicate = And(predicate, GreaterThan(self._row_key, after))
        rows = nsmallest(
            size + 1,
            self._matching(table, snapshot, projection, predicate, scope),
            key=lambda item: item[0],
        )
        if any(left[0] == right[0] for left, right in pairwise(rows)):
            raise ViewUnavailable
        return PinnedRows(identity, str(snapshot.snapshot_id), tuple(rows[:size]))

    def _projection(self, table, snapshot, scope):
        schema = table.schemas().get(snapshot.schema_id)
        if schema is None:
            raise ViewUnavailable
        projection = tuple(dict.fromkeys((self._row_key, *scope.columns)))
        fields = {}
        for name in dict.fromkeys(
            (*projection, *(name for name, _ in scope.equalities))
        ):
            try:
                field = schema.find_field(name)
                current_field = table.schema().find_field(name)
            except ValueError as exc:
                raise ViewUnavailable from exc
            if (
                self._field_ids.get(name) != field.field_id
                or field.field_id != current_field.field_id
                or field.field_type != current_field.field_type
            ):
                raise ViewUnavailable
            fields[name] = field
        key_field = fields[self._row_key]
        if not key_field.required:
            raise ViewUnavailable
        key_type = self._key_type(key_field)
        predicate = AlwaysTrue()
        for name, value in scope.equalities:
            if type(value) is not self._key_type(fields[name]):
                raise ViewUnavailable
            predicate = And(predicate, EqualTo(name, value))
        return key_type, projection, predicate

    def changes(
        self,
        start: str,
        end: str,
        scope: AccessScope,
        after: tuple[str, int | str] | None,
        size: int,
        expected_identity: str | None,
    ) -> PinnedChanges:
        table = self._load()
        identity = str(table.metadata.table_uuid)
        if expected_identity is not None and identity != expected_identity:
            raise ViewUnavailable
        lower = self._resolve_snapshot(table, start)
        upper = self._resolve_snapshot(table, end)
        commits = self._append_lineage(table, lower.snapshot_id, upper)
        projections = [self._projection(table, snapshot, scope) for snapshot in commits]
        if after is not None:
            try:
                offset = next(
                    i
                    for i, snapshot in enumerate(commits)
                    if str(snapshot.snapshot_id) == after[0]
                )
            except StopIteration as exc:
                raise ViewUnavailable from exc
            commits = commits[offset:]
            projections = projections[offset:]

        items = []
        for snapshot, (key_type, projection, predicate) in zip(
            commits, projections, strict=True
        ):
            snapshot_id = str(snapshot.snapshot_id)
            if after is not None and snapshot_id == after[0]:
                if type(after[1]) is not key_type:
                    raise ViewUnavailable
                predicate = And(predicate, GreaterThan(self._row_key, after[1]))
            scan = table.incremental_append_scan(
                from_snapshot_id_exclusive=snapshot.parent_snapshot_id,
                to_snapshot_id_inclusive=snapshot.snapshot_id,
                row_filter=predicate,
                selected_fields=projection,
            )
            remaining = size - len(items)
            rows = nsmallest(
                remaining + 1, self._scan_rows(scan, scope), key=lambda item: item[0]
            )
            if any(left[0] == right[0] for left, right in pairwise(rows)):
                raise ViewUnavailable
            items.extend(
                ((snapshot_id, key), Change(snapshot_id=snapshot_id, item=row))
                for key, row in rows[:remaining]
            )
            if len(items) == size:
                break
        return PinnedChanges(identity, tuple(items))

    @staticmethod
    def _append_lineage(table, lower_id, snapshot):
        lineage = []
        while snapshot.snapshot_id != lower_id:
            if len(lineage) >= 100:
                raise ReadBudgetExceeded
            if (
                snapshot.summary is None
                or snapshot.summary.operation != Operation.APPEND
            ):
                raise UnsupportedChangeRange
            lineage.append(snapshot)
            if snapshot.parent_snapshot_id is None:
                raise ViewUnavailable
            snapshot = table.snapshot_by_id(snapshot.parent_snapshot_id)
            if snapshot is None:
                raise ViewUnavailable
        return list(reversed(lineage))

    @staticmethod
    def _key_type(field):
        if isinstance(field.field_type, (IntegerType, LongType)):
            return int
        if isinstance(field.field_type, StringType):
            return str
        raise ViewUnavailable

    def _matching(
        self, table, snapshot, projection, predicate, scope
    ) -> Iterator[tuple[Any, dict]]:
        scan = table.scan(
            snapshot_id=snapshot.snapshot_id,
            selected_fields=projection,
            row_filter=predicate,
        )
        yield from self._scan_rows(scan, scope)

    def _scan_rows(self, scan, scope) -> Iterator[tuple[Any, dict]]:
        try:
            count = 0
            with scan.to_arrow_batch_reader() as batches:
                for batch in batches:
                    count += batch.num_rows
                    if count > self._max_scan_rows:
                        raise ReadBudgetExceeded
                    for row in batch.to_pylist():
                        key = row[self._row_key]
                        if key is None:
                            raise ViewUnavailable
                        yield (
                            key,
                            {
                                column: to_jsonable_python(row[column])
                                for column in scope.columns
                            },
                        )
        except FileNotFoundError as exc:
            raise ViewUnavailable from exc
