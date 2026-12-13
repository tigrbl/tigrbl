from __future__ import annotations

import inspect

import httpx
import pytest

from tigrbl import TigrblApp
from tigrbl import TigrblRouter
from tigrbl import TableBase
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
async def test_rest_list_and_delete(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_list_delete_widget"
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
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            await client.post("/widget", json={"name": "One"})
            await client.post("/widget", json={"name": "Two"})
            listing = await client.get("/widget")
            assert listing.status_code == 200
            assert len(listing.json()) >= 2
            clear = await client.delete("/widget")
            assert clear.status_code == 200

