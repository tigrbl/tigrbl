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
async def test_rest_and_client_rest_match(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_parity_widget"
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

        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as http_client:
            rest = await http_client.post(
                "/widget",
                json={"name": "Parity"},
            )
        assert rest.status_code == 201
        client_result = await client.apost("/widget", data={"name": "Parity"})
        assert client_result["name"] == "Parity"

