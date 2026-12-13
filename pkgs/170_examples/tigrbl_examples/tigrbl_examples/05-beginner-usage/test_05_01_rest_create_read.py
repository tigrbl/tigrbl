from __future__ import annotations

import inspect

import httpx
import pytest

from tigrbl import TableBase, TigrblApp
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
async def test_rest_create_and_read(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_rest_widget"
        __allow_unmapped__ = True

        name = Column(String, nullable=False)

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result

    app.attach_diagnostics(prefix="", app=app)

    async with live_server(app) as base_url:
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            create = await client.post("/widget", json={"name": "Alpha"})
            assert create.status_code == 201
            item_id = create.json()["id"]
            read = await client.get(f"/widget/{item_id}")
            assert read.status_code == 200
            assert read.json()["name"] == "Alpha"

