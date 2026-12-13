from __future__ import annotations

import inspect

import pytest
from tigrbl_client import TigrblClient

from tigrbl import TableBase, TigrblApp
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import F, IO, S, String, acol


@pytest.mark.asyncio
async def test_rpc_create_via_client(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_rpc_widget"
        __allow_unmapped__ = True

        name = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create",), out_verbs=("read",)),
        )

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result
    app.mount_jsonrpc(prefix="/rpc")

    app.attach_diagnostics(prefix="", app=app)

    async with live_server(app) as base_url:
        client = TigrblClient(f"{base_url}/rpc")
        result = await client.acall("Widget.create", params={"name": "Bravo"})
        assert result["name"] == "Bravo"

