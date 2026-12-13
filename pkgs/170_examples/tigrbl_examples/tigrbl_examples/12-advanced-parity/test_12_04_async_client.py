from __future__ import annotations

import inspect

import pytest

from tigrbl_client import TigrblClient

from tigrbl import TableBase, TigrblApp, TigrblRouter
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
async def test_async_client_get(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_async_client_widget"
        __allow_unmapped__ = True

        name = Column(String, nullable=False)

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result

    router = TigrblRouter()
    app.include_router(router)
    app.attach_diagnostics(prefix="")

    async with live_server(app) as base_url:
        client = TigrblClient(base_url)
        created = await client.apost("/widget", data={"name": "Async"})
        item_id = created["id"]
        response = await client.aget(f"/widget/{item_id}")
        assert response["name"] == "Async"

