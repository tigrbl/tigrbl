"""An operation allowlist must not expose storage-only fields in public schemas."""

from tigrbl import bind
from tigrbl._spec import IO, S
from tigrbl.factories.column import acol
from tigrbl.orm.mixins import GUIDPk
from tigrbl.orm.tables import TableBase
from tigrbl.types import String


def test_internal_column_excluded_from_default_operation_schemas() -> None:
    class ProjectionRecord(TableBase, GUIDPk):
        TABLE_PROFILE = "rest_bulk_crud"
        __tablename__ = "internal_column_projection"
        __resource__ = "projectionrecord"
        label = acol(
            storage=S(type_=String, nullable=False),
            io=IO(in_verbs=("create", "update"), out_verbs=("read", "list")),
        )
        write_only = acol(
            storage=S(type_=String, nullable=True),
            io=IO(in_verbs=("bulk_create",), sensitive=True),
        )
        protected = acol(
            storage=S(type_=String, nullable=True),
            io=IO(
                in_verbs=("internal_write",),
                out_verbs=("internal_read",),
                sensitive=True,
            ),
        )

    bind(ProjectionRecord)
    for schema in (
        ProjectionRecord.schemas.create.in_,
        ProjectionRecord.schemas.update.in_,
        ProjectionRecord.schemas.read.out,
        ProjectionRecord.schemas.list.out,
    ):
        assert "label" in schema.model_fields
        assert "protected" not in schema.model_fields

    for alias in ("bulk_create", "bulk_update", "bulk_replace", "bulk_delete"):
        operation = getattr(ProjectionRecord.schemas, alias)
        for schema in (operation.in_, operation.out):
            assert "protected" not in schema.model_fields
            assert "write_only" not in schema.model_fields
