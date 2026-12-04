from tigrbl_engine_iceberg import IcebergReadProvider
from tigrbl_ops_ltap import LtapService


def orders_service(catalog, resolve_scope):
    provider = IcebergReadProvider(
        catalog,
        "sales.orders",
        row_key="id",
        field_ids={"id": 1, "tenant": 2},
    )
    return LtapService({"orders": provider}, resolve_scope)
