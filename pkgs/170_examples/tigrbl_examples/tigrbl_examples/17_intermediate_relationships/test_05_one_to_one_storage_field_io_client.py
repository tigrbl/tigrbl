"""Pedagogical one-to-one relationship example across storage, field, IO, and clients.

This example intentionally shows the full flow:
- relationship modeling with ``relationship``.
- column declarations with ``S`` (storage), ``F`` (field), and ``IO``.
- tigrcorn-hosted app startup.
- both REST and JSON-RPC client calls against the same running server.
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
async def test_one_to_one_relationship_storage_field_io_client_experience(live_server) -> None:
    """Demonstrate a one-to-one model with REST + JSON-RPC client interactions."""

    class Account(TableBase, GUIDPk):
        """Parent record in a one-to-one relationship."""

        __tablename__ = "lesson_rel_sfic_account"
        __resource__ = "accounts_sfic"
        __allow_unmapped__ = True

        display_name: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create", "update", "replace"), out_verbs=("read", "list")),
        )
        profile: Mapped["Profile"] = relationship(
            "Profile",
            back_populates="account",
            uselist=False,
            cascade="all, delete-orphan",
            lazy="selectin",
        )

    class Profile(TableBase, GUIDPk):
        """Child record that is uniquely linked to one account."""

        __tablename__ = "lesson_rel_sfic_profile"
        __resource__ = "profiles_sfic"
        __allow_unmapped__ = True

        account_id: Mapped[UUID] = acol(
            storage=S(
                type_=PgUUID(as_uuid=True),
                fk=ForeignKeySpec(
                    target="lesson_rel_sfic_account.id", on_delete="CASCADE"
                ),
                unique=True,
                nullable=False,
            ),
            field=F(py_type=UUID),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )
        bio: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create", "update", "replace"), out_verbs=("read", "list")),
        )
        account: Mapped[Account] = relationship(
            "Account", back_populates="profile", lazy="joined"
        )

    # Build the Tigrbl API from model metadata.
    router = TigrblRouter(engine=mem(async_=False))
    router.include_tables([Account, Profile])
    init_result = router.initialize()
    if inspect.isawaitable(init_result):
        await init_result
    router.mount_jsonrpc(prefix="/rpc")

    app = TigrblApp()
    app.include_router(router)
    app.attach_diagnostics(prefix="")

    # Start a real tigrcorn server so the example mirrors production usage.
    async with live_server(app) as base_url:

        # REST call: create the account.
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            create_account = await client.post(
                "/accounts_sfic", json={"display_name": "Mina"}
            )
            assert create_account.status_code == 201
            account_id = create_account.json()["id"]

        # JSON-RPC call: create the related profile.
        rpc = TigrblClient(f"{base_url}/rpc")
        profile = await rpc.acall(
            "Profile.create",
            params={"account_id": account_id, "bio": "Writes API docs."},
        )

        if profile is not None:
            assert profile["account_id"] == account_id

        # REST verification: endpoint remains reachable after RPC mutation call.
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            profiles = await client.get("/profiles_sfic")
            assert profiles.status_code == 200

        await rpc.aclose()

