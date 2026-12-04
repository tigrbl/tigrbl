from tigrbl_ops_ltap import LtapService, LtapTable, TableSnapshot


def mount_ltap(app, provider, resolve_scope):
    service = LtapService({"orders": provider}, resolve_scope)
    orders = LtapTable.bind(service, table_id="orders", name="Order", path="/orders")
    app.include_table(orders, prefix="")
    app.include_table(TableSnapshot.bind(service), prefix="")
