import asyncio
from threading import Event

import httpx
import pytest

from tigrbl import TigrblApp


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_migration_startup_gates_requests(fail):
    attempts = []
    loop = asyncio.get_running_loop()
    migration_started = asyncio.Event()
    release_migration = Event()

    def upgrade():
        attempts.append("upgrade")
        loop.call_soon_threadsafe(migration_started.set)
        if not release_migration.wait(timeout=10):
            raise TimeoutError("test did not release the migration")
        if fail:
            raise RuntimeError("migration failed")

    app = TigrblApp(
        startup_migrations=upgrade, mount_system=False, warmup_on_startup=False
    )

    async def assert_websocket_unavailable():
        messages = []

        async def receive():
            pytest.fail("the request handler ran while migrations were pending")

        async def send(message):
            messages.append(message)

        await app(
            {"type": "websocket", "path": "/", "asgi": {"version": "3.0"}},
            receive,
            send,
        )
        assert messages == [{"type": "websocket.close", "code": 1013}]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/")).status_code == 503
        received = iter(({"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}))
        messages = []

        async def receive():
            return next(received)

        async def send(message):
            messages.append(message)

        lifespan = asyncio.create_task(
            app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
        )
        try:
            await asyncio.wait_for(migration_started.wait(), timeout=5)
            assert (await client.get("/")).status_code == 503
            await assert_websocket_unavailable()
        finally:
            release_migration.set()
            await lifespan
        expected = "lifespan.startup.failed" if fail else "lifespan.startup.complete"
        assert messages[0]["type"] == expected
        assert (await client.get("/")).status_code == (503 if fail else 200)
        if fail:
            await assert_websocket_unavailable()
    assert attempts == ["upgrade"]
