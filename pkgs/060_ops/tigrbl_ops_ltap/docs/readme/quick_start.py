from tigrbl_ops_ltap.contracts import SnapshotList

request = SnapshotList(table_id="orders", page_size=25)
assert request.table_id == "orders"
assert request.cursor is None
