from .engine import RedisEngine, redis_engine
from .session import RedisSession
from .subscription_quotas import RedisSubscriptionQuotaStore


class _Registration:
    def migration_capabilities(self, *, spec):
        from tigrbl_migrations.publication.redis import migration_capabilities

        return migration_capabilities(spec=spec)

    def migration_provider(self, *, spec):
        from tigrbl_migrations.publication.redis import migration_provider

        return migration_provider(spec=spec)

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
