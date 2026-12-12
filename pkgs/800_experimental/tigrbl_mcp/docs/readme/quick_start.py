import uvicorn
from tigrbl.factories.app import deriveApp
from tigrbl.factories.engine import mem
from tigrbl_mcp import TigrblMCP

from app import Note  # Demo table from this checkout


def build_service():
    App = deriveApp(
        title="Notes", version="1.0", engine=mem(async_=False), tables=(Note,)
    )
    app = App()
    app.initialize()
    return TigrblMCP.from_app(app, name="notes")


if __name__ == "__main__":
    service = build_service()
    mcp_http = service.asgi_app("streamable-http")
    uvicorn.run(mcp_http, host="127.0.0.1", port=8000, lifespan="on")
