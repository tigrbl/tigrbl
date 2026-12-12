"""Tigrbl implementation for the WebSocketTable table-class equivalence."""

from __future__ import annotations

from tigrbl import OpSpec, TigrblApp, WebSocketSession, WebSocketTable, WsBindingSpec
from tigrbl.types import Column, String
from tigrbl_core._spec import TextFramingSpec


class WidgetWebSocketTable(WebSocketTable):
    """A Widget resource authored with Tigrbl WebSocketTable."""

    __tablename__ = "widgets_web_socket_table"
    __allow_unmapped__ = True

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)


async def widget_socket(websocket):
    """Echo one Widget message through Tigrbl's WebSocket runtime surface."""

    await websocket.accept()
    message = await websocket.receive_text()
    await websocket.send_text(f"widget:{message}")
    await websocket.close()

app = TigrblApp(
    engine={"kind": "sqlite", "mode": "memory", "async": False},
    ops=(
        OpSpec(
            alias="widget_socket",
            target="custom",
            persist="skip",
            expose_routes=False,
            expose_rpc=False,
            expose_method=False,
            exchange="bidirectional_stream",
            bindings=(WsBindingSpec(proto="ws", path="/widgetwebsockettable", framing=TextFramingSpec()),),
            handler=WebSocketSession(widget_socket),
        ),
    ),
)
app.include_table(WidgetWebSocketTable)
app.initialize()
