from __future__ import annotations

from dataclasses import dataclass, replace

from tigrbl_concrete._concrete._engine import EngineProvider


@dataclass
class _FakeSpec:
    kind: str = "sqlite"
    async_: bool = False
    path: str | None = "db.sqlite"
    pool: str | None = None
    user: str | None = None
    pwd: str | None = None
    host: str | None = None
    port: int | None = None
    name: str | None = None
    pool_size: int = 10
    max: int = 20

    def build(self):
        raise RuntimeError(
            "Unknown or unavailable engine kind 'sqlite'. Installed engine kinds: (none)."
        )


def test_engine_provider_uses_concrete_builder_fallback(monkeypatch):
    from tigrbl_concrete.engine import builders

    monkeypatch.setattr(
        builders,
        "blocking_sqlite_engine",
        lambda **kw: ("sync_sqlite", lambda: kw),
    )

    provider = EngineProvider(_FakeSpec())
    engine, maker = provider.ensure()

    assert engine == "sync_sqlite"
    assert maker() == {"path": "db.sqlite", "pool": None}


def test_concrete_provider_keeps_orm_sessions_with_native_registration(monkeypatch):
    from sqlalchemy.orm import Session

    from tigrbl_core._spec import EngineSpec
    from tigrbl_core._spec import registry
    from tigrbl_core._spec.plugins import load_engine_plugins

    class NativeRegistration:
        orm_compatible = False

        def build(self, **_):
            return "native_engine", lambda: "native_session"

    load_engine_plugins()
    monkeypatch.setitem(registry._ENGINE_REGISTRY, "sqlite", NativeRegistration())
    spec = EngineSpec(kind="sqlite", memory=True)
    provider = EngineProvider(spec)
    orm_engine, maker = provider.ensure()
    try:
        with maker() as session:
            assert isinstance(session, Session)
        assert spec.build()[1]() == "native_session"
        native_spec = replace(spec, mapping={"native_session": True})
        assert EngineProvider(native_spec).ensure()[1]() == "native_session"
    finally:
        orm_engine.dispose()
