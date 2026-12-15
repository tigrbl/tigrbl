from tigrbl import LtapTable, SnapshotTable
from tigrbl_ops_ltap import LtapService


def mount_ltap(app, provider, resolve_scope):
    service = LtapService({"orders": provider}, resolve_scope)
    orders = LtapTable.bind(service, table_id="orders", name="Order", path="/orders")
    app.include_table(orders, prefix="")
    app.include_table(SnapshotTable.bind(service), prefix="")
