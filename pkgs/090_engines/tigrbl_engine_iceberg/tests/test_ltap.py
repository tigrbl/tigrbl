import pyarrow as pa
import pytest
from httpx import ASGITransport, AsyncClient
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.expressions import EqualTo
from pyiceberg.schema import Schema
from pyiceberg.types import LongType, NestedField, StringType
from tigrbl import LtapTable, SnapshotTable, TigrblApp
from tigrbl_core._spec import EngineSpec
from tigrbl_core._spec.engine_op_capabilities import require_engine_operation
from tigrbl_engine_iceberg import IcebergReadProvider, plugin
from tigrbl_ops_ltap import (
    AccessScope,
    LtapService,
    RegisteredTableProvider,
)
from tigrbl_ops_ltap.contracts import GET_SNAPSHOT, READ_CHANGES, SnapshotMissing


@pytest.fixture
def lake(tmp_path):
    file_io = {"py-io-impl": "pyiceberg.io.fsspec.FsspecFileIO"}
    config = {
        **file_io,
        "uri": "sqlite:///" + (tmp_path / "catalog.db").as_posix(),
        "warehouse": (tmp_path / "warehouse").as_posix(),
    }
    writer = SqlCatalog("local", **config)
    reader = SqlCatalog("local", **config)
    try:
        writer.create_namespace("demo")
        table = writer.create_table(
            "demo.orders",
            Schema(
                NestedField(1, "id", LongType(), required=True),
                NestedField(2, "tenant", StringType()),
            ),
        )
        provider = IcebergReadProvider(
            reader,
            "demo.orders",
            row_key="id",
            field_ids={"id": 1, "tenant": 2},
            file_io=file_io,
        )
        yield table, provider
    finally:
        reader.engine.dispose()
        writer.engine.dispose()


def append(table, ids, tenants):
    schema = pa.schema(
        [pa.field("id", pa.int64(), nullable=False), pa.field("tenant", pa.string())]
    )
    table.append(pa.Table.from_pydict({"id": ids, "tenant": tenants}, schema=schema))


def test_registered_table_binds_without_catalog_io(lake, monkeypatch):
    writer, provider = lake
    openings = []

    def open_catalog(name, **properties):
        openings.append(name)
        return provider._catalog

    monkeypatch.setattr(plugin, "load_catalog", open_catalog)
    plugin.register()
    engine = EngineSpec.from_any(
        {
            "kind": "iceberg",
            "catalog": {"name": "demo"},
            "tables": {
                "orders": {
                    "identifier": "demo.orders",
                    "row_key": "id",
                    "field_ids": {"id": 1, "tenant": 2},
                }
            },
        }
    )
    assert engine.capabilities().engine == "iceberg"
    assert engine.operation_bindings(table="absent") == ()
    bindings = RegisteredTableProvider(engine, "orders").operation_bindings()
    get = require_engine_operation(bindings, GET_SNAPSHOT)
    assert openings == []
    with pytest.raises(SnapshotMissing):
        get(None)
    append(writer, [1], ["allowed"])
    assert get(None).snapshot_id == str(writer.current_snapshot().snapshot_id)
    assert openings == ["demo"]


def test_read_changes_is_omitted_without_a_matching_offer(lake, monkeypatch):
    _, provider = lake
    bindings = tuple(
        binding
        for binding in provider.operation_bindings()
        if not binding.capability.satisfies(READ_CHANGES)
    )
    monkeypatch.setattr(provider, "operation_bindings", lambda: bindings)
    service = LtapService({"orders": provider}, lambda *args: None)
    table = LtapTable.bind(
        service, table_id="orders", name="Order", path="/orders", expose_changes=True
    )
    assert {op.alias for op in table.TABLE_PROFILE.ops} == {"read", "list"}


@pytest.mark.asyncio
async def test_append_only_change_range_over_both_transports(lake, monkeypatch):
    writer, provider = lake
    append(writer, [1], ["allowed"])
    start = str(writer.current_snapshot().snapshot_id)
    append(writer, [4, 2, 99], ["allowed", "allowed", "other"])
    middle = str(writer.current_snapshot().snapshot_id)
    append(writer, [3], ["allowed"])
    end = str(writer.current_snapshot().snapshot_id)
    scopes = {"allowed": True, "calls": 0}
    load = provider._load

    def counted_load():
        scopes["calls"] += 1
        return load()

    def scope(principal, action, table, request):
        if scopes["allowed"] and action == "ltap.read_changes":
            return AccessScope(
                "allowed", principal["id"], ("id",), (("tenant", "allowed"),)
            )
        return None

    monkeypatch.setattr(provider, "_load", counted_load)
    service = LtapService({"orders": provider}, scope)
    default = LtapTable.bind(service, table_id="orders", name="Order", path="/orders")
    assert {op.alias for op in default.TABLE_PROFILE.ops} == {"read", "list"}
    app = TigrblApp()
    app.include_table(
        LtapTable.bind(
            service,
            table_id="orders",
            name="Order",
            path="/orders",
            expose_changes=True,
        )
    )
    app.set_auth(authn=lambda request: {"id": "alice"}, authorize=lambda *args: True)
    app.mount_jsonrpc()
    path = "/orders/_ops/read_changes"
    query = {
        "from_snapshot": start,
        "to_snapshot": end,
        "mode": "append_only",
        "page_size": 1,
    }
    assert "post" in app.openapi()["paths"][path]
    assert "Order.read_changes" in {entry["name"] for entry in app.openrpc()["methods"]}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def rpc(params):
            response = await client.post(
                "/rpc",
                json={"id": 1, "method": "Order.read_changes", "params": params},
            )
            return response.json()

        first = await client.post(path, json=query)
        assert first.status_code == 200, first.text
        assert first.json()["items"] == [
            {"snapshot_id": middle, "operation": "insert", "item": {"id": 2}}
        ]
        continuation = {**query, "cursor": first.json()["cursor"]}
        assert continuation["cursor"]
        writer.delete(EqualTo("id", 2))
        new_head = str(writer.current_snapshot().snapshot_id)
        second = (await rpc(continuation))["result"]
        assert second["items"] == [
            {"snapshot_id": middle, "operation": "insert", "item": {"id": 4}}
        ]
        third = (await rpc({**continuation, "cursor": second["cursor"]}))["result"]
        assert third["items"] == [
            {"snapshot_id": end, "operation": "insert", "item": {"id": 3}}
        ]
        assert third["cursor"] is None
        assert (await client.post(path, json={**query, "from_snapshot": end})).json()[
            "items"
        ] == []
        assert (
            await client.post(path, json={**query, "to_snapshot": "0"})
        ).status_code == 404
        assert (
            await client.post(
                path, json={**query, "from_snapshot": end, "to_snapshot": start}
            )
        ).status_code == 409
        assert (
            await client.post(path, json={**query, "to_snapshot": new_head})
        ).status_code == 422
        assert (
            await client.post(path, json={**query, "mode": "net"})
        ).status_code == 422
        assert (
            await client.post(path, json={**continuation, "from_snapshot": middle})
        ).status_code == 409
        assert (
            await client.post(path, json={**continuation, "mode": "net"})
        ).status_code == 409
        scopes["allowed"] = False
        calls = scopes["calls"]
        assert (await client.post(path, json=continuation)).status_code == 403
        assert "error" in await rpc(continuation)
        assert scopes["calls"] == calls
        scopes["allowed"] = True
        writer.maintenance.expire_snapshots().by_id(int(middle)).commit()
        assert (await client.post(path, json=query)).status_code == 409
        assert "error" in await rpc(continuation)


@pytest.mark.asyncio
async def test_transport_parity_and_pinned_pagination(lake, monkeypatch):
    writer, provider = lake
    append(writer, [3, 99], ["allowed", "other"])
    initial = str(writer.current_snapshot().snapshot_id)
    append(writer, [1, 4], ["allowed", "allowed"])
    pinned = str(writer.current_snapshot().snapshot_id)
    original_ids = {str(snapshot.snapshot_id) for snapshot in writer.snapshots()}
    state = {"allow": False, "principal": "alice", "loads": 0}
    load = provider._load

    def tracked_load():
        state["loads"] += 1
        return load()

    monkeypatch.setattr(provider, "_load", tracked_load)

    def scope(principal, action, table, request):
        if not principal or table != "orders":
            return None
        return AccessScope(
            "allowed", principal["id"], ("id",), (("tenant", "allowed"),)
        )

    service = LtapService({"orders": provider}, scope)
    app = TigrblApp()
    app.include_table(
        LtapTable.bind(service, table_id="orders", name="Order", path="/orders"),
        prefix="",
    )
    snapshots = SnapshotTable.bind(service)
    assert snapshots.__name__ == "SnapshotTable"
    assert snapshots.TABLE_PROFILE.kind == "ltap.snapshottable"
    app.include_table(snapshots, prefix="")
    app.set_auth(
        authn=lambda request: {"id": state["principal"]},
        authorize=lambda request, model, alias, payload, user: state["allow"],
    )
    app.mount_jsonrpc()
    openapi = app.openapi()
    list_parameters = openapi["paths"]["/tables/{table_id}/snapshots"]["get"][
        "parameters"
    ]
    assert {(param["name"], param["in"]) for param in list_parameters} == {
        ("table_id", "path"),
        ("cursor", "query"),
        ("page_size", "query"),
    }
    methods = {method["name"] for method in app.openrpc()["methods"]}
    assert {
        "Order.read",
        "Order.list",
        "SnapshotTable.read",
        "SnapshotTable.list",
    } <= methods

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def rpc(method, **params):
            response = await client.post(
                "/rpc",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": params,
                },
            )
            assert response.status_code == 200, response.text
            return response.json()

        root = "/tables/orders/snapshots"
        assert (await client.get(root)).status_code == 403
        assert "error" in await rpc("SnapshotTable.list", table_id="orders")
        assert state["loads"] == 0
        state["allow"] = True

        first = await client.get(root, params={"page_size": 1})
        assert first.status_code == 200, first.text
        first_history = first.json()
        assert len(first_history["items"]) == 1
        assert first_history["cursor"]
        first_data = await rpc("Order.list", page_size=1)
        assert first_data["result"]["items"] == [{"id": 1}], first_data

        append(writer, [2], ["allowed"])
        writer.delete(EqualTo("id", 3))
        second_history = await rpc(
            "SnapshotTable.list",
            table_id="orders",
            page_size=1,
            cursor=first_history["cursor"],
        )
        histories = first_history["items"] + second_history["result"]["items"]
        assert len(histories) == 2
        assert {item["snapshot_id"] for item in histories} == original_ids
        assert all(
            set(item) == {"snapshot_id", "committed_at", "parent_snapshot_id"}
            for item in histories
        )
        parents = {item["snapshot_id"]: item["parent_snapshot_id"] for item in histories}
        assert parents == {initial: None, pinned: initial}
        historical = await rpc("Order.list", as_of_snapshot=initial)
        assert historical["result"]["items"] == [{"id": 3}]
        assert second_history["result"]["cursor"] is None

        token = first_data["result"]["cursor"]
        second_data = await client.get(
            "/orders", params={"page_size": 1, "cursor": token}
        )
        assert second_data.status_code == 200, second_data.text
        assert second_data.json()["items"] == [{"id": 3}]
        last = await rpc("Order.list", page_size=1, cursor=second_data.json()["cursor"])
        assert last["result"] == {
            "snapshot_id": pinned,
            "items": [{"id": 4}],
            "cursor": None,
        }
        row = await client.get("/orders/3", params={"as_of_snapshot": pinned})
        assert row.status_code == 200, row.text
        assert (await client.get("/orders/3")).status_code == 404
        assert (await client.get("/orders")).json()["items"] == [
            {"id": 1},
            {"id": 2},
            {"id": 4},
        ]
        assert (
            row.json()
            == (await rpc("Order.read", item_id="3", as_of_snapshot=pinned))["result"]
        )
        exact = await client.get(f"{root}/{pinned}")
        assert (
            exact.json()
            == (await rpc("SnapshotTable.read", table_id="orders", snapshot_id=pinned))[
                "result"
            ]
        )
        head = await client.get(root + "/_ops/current")
        assert (
            head.json()
            == (await rpc("SnapshotTable.read", table_id="orders"))["result"]
        )
        assert head.json()["snapshot_id"] != pinned
        assert (
            await client.get("/orders/99", params={"as_of_snapshot": pinned})
        ).status_code == 404
        assert (await client.get("/orders", params={"page_size": 0})).status_code == 400
        assert "error" in await rpc("Order.list", page_size=0)
        assert (await client.get(f"{root}/0")).status_code == 404
        assert "error" in await rpc(
            "SnapshotTable.read", table_id="orders", snapshot_id="0"
        )
        state["allow"] = False
        loads = state["loads"]
        assert "error" in await rpc("Order.list", page_size=1, cursor=token)
        assert state["loads"] == loads
        state["allow"] = True
        state["principal"] = "bob"
        assert (
            await client.get("/orders", params={"page_size": 1, "cursor": token})
        ).status_code == 409
