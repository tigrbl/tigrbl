"""Live HTTP examples use the listener owned by Tigrcorn."""

from contextlib import asynccontextmanager


@asynccontextmanager
async def serve_tigrcorn(app):
    from tigrcorn import EmbeddedServer
    from tigrcorn.config.load import build_config

    host = "127.0.0.1"
    config = build_config(host=host, port=0, http_versions=["1.1"])
    async with EmbeddedServer(app, config) as server:
        port = server.bound_endpoints()[0][1]
        yield f"http://{host}:{port}"
