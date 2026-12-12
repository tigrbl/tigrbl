import uvicorn
from tigrbl.factories.app import deriveApp
from tigrbl.factories.engine import mem
from tigrbl_mcp import TigrblMCP

from app import Note  # Demo table from this checkout


def build_app(*, enable_mcp=True):
    App = deriveApp(
        title="Notes", version="1.0", engine=mem(async_=False), tables=(Note,)
    )
    app = App()
    app.initialize()
    if not enable_mcp:
        return app
    service = TigrblMCP.from_app(app, name="notes")
    return service.wrap_asgi(app)


if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=8000, lifespan="on")
