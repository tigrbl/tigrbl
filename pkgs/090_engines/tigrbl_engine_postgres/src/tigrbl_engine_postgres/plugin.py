from __future__ import annotations

from .engine import postgres_capabilities, postgres_engine
from .migrations import capabilities as migration_capabilities
from .migrations import provider as migration_provider


class _Registration:
    orm_compatible = False
    migration_capabilities = staticmethod(migration_capabilities)
    migration_provider = staticmethod(migration_provider)

    def build(self, *, mapping, spec, dsn):
        return postgres_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec, mapping=None):
        return postgres_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("postgres", _Registration())
