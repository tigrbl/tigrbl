from sqlalchemy import create_engine
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from ._publication import MariaDBPublication, reader_config
from .engine import _mariadb_url, mariadb_capabilities, mariadb_engine


class _Registration:
    @staticmethod
    def _publication_config(spec):
        mapping = spec.mapping or {}
        if (
            spec.kind != "mariadb"
            or spec.async_
            or mapping.get("publication_reader_dsn") is None
        ):
            return None
        url = _mariadb_url(mapping, spec.dsn)
        return url, reader_config(mapping, url)

    def migration_capabilities(self, *, spec):
        if self._publication_config(spec) is None:
            return MigrationCapabilities()
        return MigrationCapabilities(
            upgrade=True,
            downgrade=True,
            rollback_on_failure=True,
            transactional_ddl=True,
            transaction_mode="versioned",
        )

    def migration_provider(self, *, spec):
        resolved = self._publication_config(spec)
        if resolved is None:
            raise ValueError(f"engine {spec.kind!r} has no migration provider")
        url, config = resolved
        admin = create_engine(
            url,
            isolation_level="READ COMMITTED",
            pool_pre_ping=True,
            hide_parameters=True,
        )
        return MariaDBPublication(admin, *config)

    def build(self, *, mapping, spec, dsn):
        if (mapping or {}).get("publication_reader_dsn") is not None:
            if self._publication_config(spec) is None:
                raise ValueError(
                    "catalog publication requires the synchronous mariadb engine"
                )
        return mariadb_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec, mapping=None):
        return mariadb_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    registration = _Registration()
    register_engine("mariadb", registration)
    register_engine("mysql", registration)
