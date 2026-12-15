"""SQLite Items fixture shared by the hot-path suite and serving images."""

from pathlib import Path

from tigrbl import TableBase, TigrblApp
from tigrbl._spec import HttpJsonRpcBindingSpec, HttpRestBindingSpec, OpSpec
from tigrbl.factories.engine import sqlitef
from tigrbl.types import Column, Integer, String


class TigrblParityBenchmarkItem(TableBase):
    __tablename__ = "benchmark_item"
    __allow_unmapped__ = True

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)

    __tigrbl_ops__ = (
        OpSpec(
            alias="BenchmarkItem.create",
            target="create",
            bindings=(
                HttpRestBindingSpec(
                    proto="http.rest",
                    methods=("POST",),
                    path="/items",
                ),
                HttpJsonRpcBindingSpec(
                    proto="http.jsonrpc",
                    rpc_method="BenchmarkItem.create",
                ),
            ),
        ),
    )


def build_app(db_path: Path) -> TigrblApp:
    app = TigrblApp(engine=sqlitef(str(db_path), async_=False), mount_system=False)
    app.include_table(TigrblParityBenchmarkItem)
    return app


async def initialize_app(app: TigrblApp) -> None:
    init_result = app.initialize()
    if hasattr(init_result, "__await__"):
        await init_result
    app.mount_jsonrpc(prefix="/rpc")


async def dispose_app(app: TigrblApp) -> None:
    engine = getattr(app, "engine", None)
    provider = getattr(engine, "provider", None)
    raw_engine = getattr(provider, "_engine", None)
    dispose = getattr(raw_engine, "dispose", None)
    if not callable(dispose):
        return
    dispose_result = dispose()
    if hasattr(dispose_result, "__await__"):
        await dispose_result
