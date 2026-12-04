from tigrbl_engine_iceberg import IcebergReadProvider


def open_catalog():
    raise AssertionError("Operation discovery does not open the catalog")


provider = IcebergReadProvider(
    open_catalog, "sales.orders", row_key="id", field_ids={"id": 1}
)
assert any(
    binding.capability.capability_id == "ltap.get_snapshot"
    for binding in provider.operation_bindings()
)
