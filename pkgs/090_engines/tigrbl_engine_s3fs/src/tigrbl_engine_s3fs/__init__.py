from .engine import (
    S3FSEngine,
    _clean_fragment,
    _connect,
    s3fs_capabilities,
    s3fs_engine,
)
from .session import S3FSSession


class _Registration:
    def migration_capabilities(self, *, spec):
        from tigrbl_migrations.publication.s3 import migration_capabilities
        from tigrbl_migrations.publication.s3fs import service_model

        return migration_capabilities(spec, service_model, _clean_fragment)

    def migration_provider(self, *, spec):
        from tigrbl_migrations.publication.s3 import migration_provider
        from tigrbl_migrations.publication.s3fs import fs_provider

        return migration_provider(spec, _connect, fs_provider, _clean_fragment)

    def build(self, *, mapping, spec, dsn):
        return s3fs_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec=None, mapping=None):
        return s3fs_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("s3fs", _Registration())


__version__ = "0.4.6"
__all__ = [
    "S3FSEngine",
    "S3FSSession",
    "s3fs_engine",
    "s3fs_capabilities",
    "register",
]
