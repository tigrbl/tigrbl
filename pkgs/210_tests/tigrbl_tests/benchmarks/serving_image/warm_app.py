"""Serve the existing Items parity fixture in the warm Tigrbl image."""

import asyncio
import os
from pathlib import Path

import uvicorn

from items_parity_fixture import build_app, initialize_app


def main():
    db_path = Path(os.environ.get("ITEMS_DATABASE", "/tmp/tigrbl-items.sqlite3"))
    app = build_app(db_path)
    asyncio.run(initialize_app(app))
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        workers=1,
        http="h11",
        access_log=False,
        log_level="warning",
        lifespan="on",
    )


if __name__ == "__main__":
    main()
