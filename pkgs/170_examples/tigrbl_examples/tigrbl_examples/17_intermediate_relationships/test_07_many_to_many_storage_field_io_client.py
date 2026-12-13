"""Pedagogical many-to-many relationship example via association table.

The example keeps everything explicit so readers can map the data model to
runtime behavior without hidden helper layers.
"""

from __future__ import annotations

import inspect

import httpx
import pytest
from tigrbl_client import TigrblClient

from tigrbl import TableBase, TigrblApp, TigrblRouter
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl._spec import F, IO, S
from tigrbl.factories import acol
from tigrbl._spec import ForeignKeySpec
from tigrbl.types import Mapped, PgUUID, String, UUID, relationship


@pytest.mark.asyncio
async def test_many_to_many_relationship_storage_field_io_client_experience(live_server) -> None:
    """Demonstrate many-to-many linking with both REST writes and RPC reads."""

    class Learner(TableBase, GUIDPk):
        """A person who can enroll in many workshops."""

        __tablename__ = "lesson_rel_sfic_learner"
        __resource__ = "learners_sfic"
        __allow_unmapped__ = True

        name: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create", "update", "replace"), out_verbs=("read", "list")),
        )
        workshop_links: Mapped[list["LearnerWorkshop"]] = relationship(
            "LearnerWorkshop",
            back_populates="learner",
            cascade="all, delete-orphan",
            lazy="selectin",
        )

    class Workshop(TableBase, GUIDPk):
        """A class that can have many learners."""

        __tablename__ = "lesson_rel_sfic_workshop"
        __resource__ = "workshops_sfic"
        __allow_unmapped__ = True

        topic: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create", "update", "replace"), out_verbs=("read", "list")),
        )
        learner_links: Mapped[list["LearnerWorkshop"]] = relationship(
            "LearnerWorkshop",
            back_populates="workshop",
            cascade="all, delete-orphan",
            lazy="selectin",
        )

    class LearnerWorkshop(TableBase, GUIDPk):
        """Association model that realizes the many-to-many relationship."""

        __tablename__ = "lesson_rel_sfic_learner_workshop"
        __resource__ = "learner_workshops_sfic"
        __allow_unmapped__ = True

        learner_id: Mapped[UUID] = acol(
            storage=S(
                type_=PgUUID(as_uuid=True),
                fk=ForeignKeySpec(
                    target="lesson_rel_sfic_learner.id", on_delete="CASCADE"
                ),
                nullable=False,
                index=True,
            ),
            field=F(py_type=UUID),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )
        workshop_id: Mapped[UUID] = acol(
            storage=S(
                type_=PgUUID(as_uuid=True),
                fk=ForeignKeySpec(
                    target="lesson_rel_sfic_workshop.id", on_delete="CASCADE"
                ),
                nullable=False,
                index=True,
            ),
            field=F(py_type=UUID),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )
        role: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create", "update", "replace"), out_verbs=("read", "list")),
        )

        learner: Mapped[Learner] = relationship(
            "Learner", back_populates="workshop_links", lazy="joined"
        )
        workshop: Mapped[Workshop] = relationship(
            "Workshop", back_populates="learner_links", lazy="joined"
        )

    app = TigrblApp(engine=mem(async_=False))
    app.include_tables([Learner, Workshop, LearnerWorkshop])
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result
    app.mount_jsonrpc(prefix="/rpc")

    router = TigrblRouter()
    app.include_router(router)
    router.attach_diagnostics(prefix="", app=app)

    async with live_server(app) as base_url:

        # REST calls create base entities and the association rows.
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            learner_response = await client.post(
                "/learners_sfic", json={"name": "Imani"}
            )
            workshop_response = await client.post(
                "/workshops_sfic", json={"topic": "API Design Fundamentals"}
            )
            assert learner_response.status_code == 201
            assert workshop_response.status_code == 201

            learner_id = learner_response.json()["id"]
            workshop_id = workshop_response.json()["id"]

            link_response = await client.post(
                "/learner_workshops_sfic",
                json={
                    "learner_id": learner_id,
                    "workshop_id": workshop_id,
                    "role": "participant",
                },
            )
            assert link_response.status_code == 201

        # JSON-RPC read confirms the relationship endpoint is queryable over RPC.
        rpc = TigrblClient(f"{base_url}/rpc")
        link = await rpc.acall("LearnerWorkshop.list", params={})
        assert isinstance(link, list)
        assert link
        assert all(isinstance(item, dict) for item in link)
        assert all(
            {"id", "learner_id", "workshop_id", "role"}.issubset(item) for item in link
        )

        await rpc.aclose()

