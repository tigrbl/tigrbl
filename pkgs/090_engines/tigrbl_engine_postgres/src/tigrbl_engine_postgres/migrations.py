"""Discover PostgreSQL migration capabilities for the storage engine."""

from sqlalchemy.engine import make_url
from tigrbl_migrations.postgres_provider import PostgresMigrationProvider as PostgresMigrationProvider

from .engine import _postgres_url


def _url(spec):
    if spec.async_:
        return None
    url = make_url(_postgres_url(spec.mapping, spec.dsn))
    if url.drivername in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    return (
        url if url.drivername in {"postgresql+psycopg", "postgresql+psycopg2"} else None
    )


def capabilities(*, spec):
    from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

    try:
        url = _url(spec)
    except ValueError:
        url = None
    if url is None:
        return MigrationCapabilities()
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="native",
    )


def provider(*, spec):
    if (url := _url(spec)) is None:
        raise ValueError("migration execution requires a synchronous PostgreSQL driver")
    return PostgresMigrationProvider(url)
