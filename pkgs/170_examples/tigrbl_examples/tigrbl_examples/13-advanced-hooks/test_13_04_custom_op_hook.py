from __future__ import annotations

import httpx
import pytest

from tigrbl import TableBase, TigrblApp, hook_ctx, op_ctx, TigrblRouter
from tigrbl.factories.engine import mem
from tigrbl._spec import F, IO, S
from tigrbl.factories import acol
from tigrbl.types import Integer, Mapped, String



@pytest.mark.asyncio
@pytest.mark.timeout(5)
async def test_custom_op_with_hook(live_server) -> None:
    class Widget(TableBase):
        __tablename__ = "hook_ops_widgets"
        __resource__ = "widget"

        id: Mapped[int] = acol(
            storage=S(type_=Integer, primary_key=True, autoincrement=True),
            io=IO(out_verbs=("read", "list")),
        )
        name: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )
        __tigrbl_cols__ = {"id": id, "name": name}

        @op_ctx(alias="ping", target="custom", arity="collection")
        def ping(cls, ctx):
            return {"pong": True}

        @hook_ctx(ops="ping", phase="POST_HANDLER")
        async def add_meta(cls, ctx):
            ctx["result"]["meta"] = "hooked"

    app = TigrblApp()
    router = TigrblRouter(engine=mem(async_=False))
    app.include_table(Widget, prefix="")
    await app.initialize()
    app.include_router(router)

    async with live_server(app) as base_url:
        async with httpx.AsyncClient() as client:
            response = await client.post(f"{base_url}/widget/ping")
        assert response.status_code == 200
        assert response.json()["meta"] == "hooked"

