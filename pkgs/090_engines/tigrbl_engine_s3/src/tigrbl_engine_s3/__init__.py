from botocore.session import get_session
from .migrations import migration_capabilities, options

from .engine import S3Engine, s3_capabilities, s3_engine
from .session import S3Session


class _Registration:
    def migration_capabilities(self, *, spec):
        client = (spec.mapping or {}).get("client")
        return migration_capabilities(
            spec,
            lambda: (
                client.meta.service_model
                if client is not None
                else get_session().get_service_model("s3")
            ),
        )

    def migration_provider(self, *, spec):
        if options(spec.mapping) is None:
            raise ValueError(
                "engine 's3' has no migration provider without publication_key"
            )
        engine, _ = self.build(mapping=spec.mapping, spec=spec, dsn=spec.dsn)
        return engine._publication_provider

    def build(self, *, mapping, spec, dsn):
        return s3_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec=None, mapping=None):
        return s3_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("s3", _Registration())


__version__ = "0.4.5.dev4"
__all__ = [
    "S3Engine",
    "S3Session",
    "s3_engine",
    "s3_capabilities",
    "register",
]
