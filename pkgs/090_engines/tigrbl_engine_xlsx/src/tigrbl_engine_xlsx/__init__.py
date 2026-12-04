from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from .migrations import provider
from .engine import WorkbookCatalog, XlsxEngine, xlsx_capabilities, xlsx_engine
from .session import XlsxSession


class _Registration:
    def build(self, *, mapping, spec, dsn):
        return xlsx_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec, mapping=None):
        return xlsx_capabilities()

    def migration_capabilities(self, *, spec):
        try:
            configured = provider(spec.mapping or {}) is not None
        except ValueError:
            configured = False
        if not configured:
            return MigrationCapabilities()
        return MigrationCapabilities(
            upgrade=True,
            downgrade=True,
            rollback_on_failure=True,
            transactional_ddl=True,
            transaction_mode="versioned",
        )

    def migration_provider(self, *, spec):
        publication = provider(spec.mapping or {})
        if publication is None:
            raise ValueError("xlsx migrations require a publication_path")
        return publication


def register() -> None:
    """Entry-point hook invoked by tigrbl to register this engine."""
    from tigrbl.engine.registry import register_engine

    register_engine("xlsx", _Registration())


__all__ = [
    "WorkbookCatalog",
    "XlsxEngine",
    "XlsxSession",
    "xlsx_engine",
    "xlsx_capabilities",
    "register",
]
