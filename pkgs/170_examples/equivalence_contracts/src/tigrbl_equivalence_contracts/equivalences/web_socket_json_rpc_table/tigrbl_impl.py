"""Tigrbl implementation for the WebSocketJsonRpcTable table-class equivalence."""

from __future__ import annotations

import json

from tigrbl import OpSpec, TigrblApp, WebSocketJsonRpcTable, WebSocketSession, WsBindingSpec
from tigrbl.types import Column, String
from tigrbl_core._spec import JsonRpcFramingSpec


class WidgetWebSocketJsonRpcTable(WebSocketJsonRpcTable):
    """A Widget resource authored with Tigrbl WebSocketJsonRpcTable."""

    __tablename__ = "widgets_web_socket_json_rpc_table"
    __allow_unmapped__ = True

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)


async def widget_socket_jsonrpc(websocket):
    """Handle one JSON-RPC envelope over Tigrbl's WebSocket runtime surface."""

    await websocket.accept(subprotocol="jsonrpc")
    envelope = json.loads(await websocket.receive_text())
    result = {"message": f"widget:{envelope['params']['message']}"}
    await websocket.send_text(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": envelope["id"],
                "result": result,
            },
            separators=(",", ":"),
        )
    )
    await websocket.close()

app = TigrblApp(
    engine={"kind": "sqlite", "mode": "memory", "async": False},
    ops=(
        OpSpec(
            alias="widget_socket_jsonrpc",
            target="custom",
            persist="skip",
            expose_routes=False,
            expose_rpc=False,
            expose_method=False,
            exchange="bidirectional_stream",
            bindings=(WsBindingSpec(proto="ws", path="/widgetwebsocketjsonrpctable", framing=JsonRpcFramingSpec()),),
            handler=WebSocketSession(widget_socket_jsonrpc),
        ),
    ),
)
app.include_table(WidgetWebSocketJsonRpcTable)
app.initialize()
