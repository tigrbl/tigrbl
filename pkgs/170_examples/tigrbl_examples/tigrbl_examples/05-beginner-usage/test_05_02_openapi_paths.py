from __future__ import annotations

import inspect

import httpx
import pytest

from tigrbl import TableBase, TigrblApp
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import F, IO, S, String, acol


@pytest.mark.asyncio
async def test_openapi_includes_widget_paths(live_server) -> None:
    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_openapi_widget"
        __allow_unmapped__ = True

        name = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Widget)
    init_result = app.initialize()
    if inspect.isawaitable(init_result):
        await init_result

    app.attach_diagnostics(prefix="", app=app)

    async with live_server(app) as base_url:
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
            response = await client.get("/openapi.json")
        assert response.status_code == 200
        paths = response.json()["paths"]
        assert "/widget" in paths
        assert "/widget/{item_id}" in paths

