from .engine import S3Engine, _clean_fragment, _connect, s3_capabilities, s3_engine
from .session import S3Session


class _Registration:
    def migration_capabilities(self, *, spec):
        from tigrbl_migrations.publication.s3 import boto_capabilities

        return boto_capabilities(spec, _clean_fragment)

    def migration_provider(self, *, spec):
        from tigrbl_migrations.publication.s3 import boto_provider, migration_provider

        return migration_provider(spec, _connect, boto_provider, _clean_fragment)

    def build(self, *, mapping, spec, dsn):
        return s3_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec=None, mapping=None):
        return s3_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("s3", _Registration())


__version__ = "0.4.6"
__all__ = [
    "S3Engine",
    "S3Session",
    "s3_engine",
    "s3_capabilities",
    "register",
]
