from __future__ import annotations

from typing import Any

import pytest

from tigrbl import AppSpec, OpSpec, RouterSpec, TigrblApp, TigrblRouter, WebSocketSession, WsBindingSpec
from tigrbl_concrete._concrete._app import App
from tigrbl_concrete._concrete._router import Router
from tigrbl_core._spec import JsonRpcFramingSpec, TextFramingSpec


async def _run_websocket(app: Any, path: str, inbound: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    pending = list(inbound)

    async def receive() -> dict[str, Any]:
        return pending.pop(0) if pending else {"type": "websocket.disconnect", "code": 1000}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(
        {"type": "websocket", "path": path, "query_string": b"", "headers": []},
        receive,
        send,
    )
    return sent


@pytest.mark.asyncio
@pytest.mark.parametrize("app_type", [App, TigrblApp, AppSpec])
async def test_websocket_route_accepts_text_and_closes_with_explicit_code(app_type) -> None:
    async def echo(ws):
        await ws.accept()
        text = await ws.receive_text()
        await ws.send_text(f"echo:{text}")
        await ws.close(code=1001)

    op = OpSpec(
        alias="echo",
        target="custom",
        persist="skip",
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
        exchange="bidirectional_stream",
        bindings=(WsBindingSpec(proto="ws", path="/ws/echo", framing=TextFramingSpec()),),
        handler=WebSocketSession(echo),
    )
    app = (
        TigrblApp.from_spec(AppSpec(ops=(op,)))
        if app_type is AppSpec
        else app_type(ops=(op,))
    )
    assert not hasattr(app, "websocket")

    sent = await _run_websocket(app, "/ws/echo", [{"type": "websocket.receive", "text": "hello"}])

    assert sent[0]["type"] == "websocket.accept"
    assert sent[1] == {"type": "websocket.send", "text": "echo:hello"}
    assert sent[2]["type"] == "websocket.close"
    assert sent[2]["code"] == 1001


@pytest.mark.asyncio
@pytest.mark.parametrize("composition", ["concrete", "facade", "spec", "nested"])
async def test_websocket_route_registration_records_prefixed_runtime_binding_metadata(composition) -> None:
    async def events(ws):
        await ws.accept()
        await ws.close()

    op = OpSpec(
        alias="events",
        target="custom",
        persist="skip",
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
        exchange="bidirectional_stream",
        bindings=(WsBindingSpec(proto="ws", path="/events", framing=JsonRpcFramingSpec()),),
        handler=WebSocketSession(events),
        extra={"summary": "Event socket"},
    )
    path = "/tenant/events"
    if composition == "spec":
        app = TigrblApp.from_spec(
            AppSpec(routers=(RouterSpec(prefix="/tenant", ops=(op,)),))
        )
    else:
        router_type = TigrblRouter if composition == "facade" else Router
        router = router_type(prefix="/tenant", ops=(op,))
        assert not hasattr(router, "websocket")
        if composition == "nested":
            outer = Router(prefix="/api")
            outer.include_router(router)
            router = outer
            path = f"/api{path}"
        app = TigrblApp() if composition == "facade" else App()
        app.include_router(router)

    assert op.bindings[0].path == "/events"
    route = next(item for item in app.websocket_routes if item.path_template == path)
    system_model = app.tables["__tigrbl_route_ops__"]
    op_spec = next(
        item
        for item in tuple(getattr(getattr(system_model, "ops", None), "all", ()) or ())
        if getattr(item, "alias", None) == "events"
    )
    binding = op_spec.bindings[0]

    assert route.name == "events"
    assert route.summary == "Event socket"
    assert binding.path == path
    assert binding.proto == "ws"
    assert binding.exchange == "bidirectional_stream"
    assert binding.framing == JsonRpcFramingSpec()
    assert binding.subprotocols == ("jsonrpc",)
    sent = await _run_websocket(app, path, [])
    assert [message["type"] for message in sent] == ["websocket.accept", "websocket.close"]


@pytest.mark.asyncio
async def test_unmatched_websocket_path_closes_without_accepting() -> None:
    async def known(ws):
        await ws.accept()
        await ws.close()

    app = TigrblApp(
        title="WebSocket Reject Contract",
        ops=(
            OpSpec(
                alias="known",
                target="custom",
                persist="skip",
                expose_routes=False,
                expose_rpc=False,
                expose_method=False,
                exchange="bidirectional_stream",
                bindings=(WsBindingSpec(proto="ws", path="/ws/known", framing=TextFramingSpec()),),
                handler=WebSocketSession(known),
            ),
        ),
    )

    sent = await _run_websocket(app, "/ws/missing", [])

    assert sent
    assert sent[0]["type"] == "websocket.close"
    assert all(message["type"] != "websocket.accept" for message in sent)
