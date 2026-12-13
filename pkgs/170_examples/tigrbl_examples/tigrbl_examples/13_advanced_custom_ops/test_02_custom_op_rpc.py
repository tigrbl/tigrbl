import inspect

import pytest
from tigrbl import TableBase, TigrblApp, op_ctx, TigrblRouter
from tigrbl_client import TigrblClient

from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl.types import Column, String


@pytest.mark.asyncio
async def test_custom_op_via_rpc(live_server):
    """Test custom op via rpc."""

    class Widget(TableBase, GUIDPk):
        __tablename__ = "lesson_custom_rpc"
        __allow_unmapped__ = True

        name = Column(String, nullable=False)

        @op_ctx(alias="ping", target="custom", arity="collection")
        def ping(cls, ctx):
            return [{"ok": True}]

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
        client = TigrblClient(base_url + "/rpc")
        result = await client.acall(f"{Widget.__name__}.ping", params={})
        assert result[0]["ok"] is True
        await client.aclose()

