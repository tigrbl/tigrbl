from .engine import RedisEngine, redis_engine
from .migrations import migration_capabilities, migration_provider
from .session import RedisSession
from .subscription_quotas import RedisSubscriptionQuotaStore


class _Registration:
    migration_capabilities = staticmethod(migration_capabilities)
    migration_provider = staticmethod(migration_provider)

    def build(self, *, mapping, spec, dsn):
        return redis_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec, mapping=None):
        return {
            "engine": "redis",
            "transactional": False,
            "async_native": False,
            "isolation_levels": set(),
            "read_only_enforced": self.migration_capabilities(spec=spec).upgrade,
        }


def register() -> None:
    """Entry point hook invoked by tigrbl to register the engine kind."""
    from tigrbl.engine.registry import register_engine

    register_engine("redis", _Registration())


__all__ = [
    "RedisEngine",
    "RedisSession",
    "RedisSubscriptionQuotaStore",
    "redis_engine",
    "register",
]
