"""Register Iceberg for catalog-owned operations."""

from threading import Lock

from pyiceberg.catalog import Catalog, load_catalog
from tigrbl_core._spec.registry import register_engine

from .provider import IcebergReadProvider


class _Registration:
    def build(self, *, mapping, spec, dsn):
        raise ValueError("Iceberg is available through catalog operations")

    def capabilities(self, *, spec, mapping=None):
        return {
            "engine": "iceberg",
            "transactional": False,
            "async_native": False,
            "read_only_enforced": False,
            "isolation_levels": set(),
        }

    def operation_bindings(self, *, spec, table):
        config = spec.mapping or {}
        binding = config.get("tables", {}).get(table)
        if binding is None:
            return ()
        properties = dict(config["catalog"])
        name = properties.pop("name", "tigrbl")
        catalog: Catalog | None = None
        lock = Lock()

        def open_catalog():
            nonlocal catalog
            with lock:
                if catalog is None:
                    catalog = load_catalog(name, **properties)
                return catalog

        return IcebergReadProvider(
            open_catalog,
            binding["identifier"],
            row_key=binding["row_key"],
            field_ids=binding["field_ids"],
            file_io=properties,
            max_scan_rows=binding.get("max_scan_rows", 100_000),
        ).operation_bindings()


def register() -> None:
    register_engine("iceberg", _Registration())
