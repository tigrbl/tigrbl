from __future__ import annotations

from tigrbl import OpSpec, TigrblApp, TigrblRouter, WebSocketSession, WsBindingSpec


app = TigrblApp(title="CLI Smoke App", version="8.0.0", mount_system=False)

async def echo_socket(ws) -> None:
    await ws.accept()
    await ws.close()


router = TigrblRouter(
    ops=(
        OpSpec(
            alias="echo_socket",
            target="custom",
            persist="skip",
            expose_routes=False,
            expose_rpc=False,
            expose_method=False,
            exchange="bidirectional_stream",
            bindings=(WsBindingSpec(proto="ws", path="/ws/echo"),),
            handler=WebSocketSession(echo_socket),
        ),
    ),
)

@router.get("/ping")
def ping() -> dict[str, bool]:
    return {"ok": True}

app.include_router(router)


def build_app() -> TigrblApp:
    return app
