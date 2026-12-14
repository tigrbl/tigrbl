from .engine import mariadb_capabilities, mariadb_engine


class _Registration:
    def migration_capabilities(self, *, spec):
        from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

        from .migrations import MariaDBMigrationProvider, configured_url

        if configured_url(spec) is None:
            return MigrationCapabilities()
        return MariaDBMigrationProvider.capabilities

    def migration_provider(self, *, spec):
        from .migrations import MariaDBMigrationProvider, configured_url

        url = configured_url(spec)
        if url is None:
            raise ValueError(
                f"engine {spec.kind!r} has no migration provider without synchronous MariaDB forward_only mode"
            )
        return MariaDBMigrationProvider(url)

    def build(self, *, mapping, spec, dsn):
        return mariadb_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec, mapping=None):
        return mariadb_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    registration = _Registration()
    register_engine("mariadb", registration)
    register_engine("mysql", registration)
