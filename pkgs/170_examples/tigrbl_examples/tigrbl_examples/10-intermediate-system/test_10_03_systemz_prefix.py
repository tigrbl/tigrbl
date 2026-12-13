from __future__ import annotations

import inspect

import httpx
import pytest

from tigrbl import TableBase, TigrblApp, TigrblRouter
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
@pytest.mark.timeout(5)
async def test_systemz_prefix_routes(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_systemz_widget"
        __allow_unmapped__ = True

        name = Column(String, nullable=False)

    app = TigrblApp(engine=mem(async_=False), system_prefix="/systemz")
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result

    router = TigrblRouter()
    app.include_router(router)
    app.attach_diagnostics()

    async with live_server(app) as base_url:
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            response = await client.get("/systemz/healthz")
        assert response.status_code == 200
        assert response.json()["ok"] is True

