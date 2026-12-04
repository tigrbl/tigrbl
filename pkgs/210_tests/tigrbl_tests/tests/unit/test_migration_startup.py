import httpx
import pytest

from tigrbl import TigrblApp


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_migration_startup_gates_requests(fail):
    attempts = []

    def upgrade():
        attempts.append("upgrade")
        if fail:
            raise RuntimeError("migration failed")

    app = TigrblApp(
        startup_migrations=upgrade, mount_system=False, warmup_on_startup=False
    )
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

        await app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
        expected = "lifespan.startup.failed" if fail else "lifespan.startup.complete"
        assert messages[0]["type"] == expected
        assert ((await client.get("/")).status_code == 503) is fail
    assert attempts == ["upgrade"]
