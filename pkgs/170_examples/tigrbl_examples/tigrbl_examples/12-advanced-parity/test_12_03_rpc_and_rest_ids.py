from __future__ import annotations

import inspect

import httpx
import pytest

from tigrbl_client import TigrblClient

from tigrbl import TableBase, TigrblApp, TigrblRouter
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
async def test_rest_and_rpc_ids_align(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_rpc_rest_ids"
        __allow_unmapped__ = True

        name = Column(String, nullable=False)

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result
    app.mount_jsonrpc(prefix="/rpc")

    router = TigrblRouter()
    app.include_router(router)
    app.attach_diagnostics(prefix="")

    async with live_server(app) as base_url:
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as http_client:
            rest = await http_client.post("/widget", json={"name": "Mix"})
        rest_id = rest.json()["id"]

        client = TigrblClient(f"{base_url}/rpc")
        rpc = await client.acall("Widget.read", params={"id": rest_id})

        assert rpc["id"] == rest_id

