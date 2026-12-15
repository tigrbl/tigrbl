import pytest

from tigrbl import Op, TigrblApp, engine_ctx, op_ctx
from tigrbl import resolver as _resolver
from tigrbl.factories.engine import mem
from tigrbl.orm.mixins import GUIDPk
from tigrbl._spec import F, IO, S
from tigrbl.factories import acol
from tigrbl import Table
from tigrbl.types import Mapped, String


@pytest.mark.unit
def test_op_spec_engine_auto_registers() -> None:
    class Widget(Table, GUIDPk):
        __tablename__ = "widgets_engine_op"

        name: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )

        ping = Op(
            alias="ping",
            target="custom",
            arity="collection",
            engine=mem(async_=True),
        )

    provider = _resolver.resolve_provider(model=Widget, op_alias="ping")
    assert provider is not None
    assert provider.spec.kind == "sqlite"
    assert provider.spec.async_ is True

    Widget.install_engines()
    provider = _resolver.resolve_provider(model=Widget, op_alias="ping")
    assert provider is not None
    assert provider.spec.async_ is True


@pytest.mark.unit
def test_op_ctx_engine_survives_install_and_alias() -> None:
    class Gadget(Table, GUIDPk):
        __tablename__ = "gadgets_engine_op"

        name: Mapped[str] = acol(
            storage=S(type_=String, nullable=False),
            field=F(py_type=str),
            io=IO(in_verbs=("create",), out_verbs=("read", "list")),
        )

        @op_ctx(alias="ping", target="custom", arity="collection")
        @engine_ctx(mem(async_=True))
        def aliased_ping(cls, ctx):
            return {"ok": True, "ctx": ctx}

        @engine_ctx(mem(async_=True))
        @op_ctx(alias="pong", target="custom", arity="collection")
        def aliased_pong(cls, ctx):
            return {"ok": True}

    app = TigrblApp(engine=mem(async_=False))
    app.include_table(Gadget)

    provider = _resolver.resolve_provider(model=Gadget, op_alias="ping")
    assert provider is not None
    assert provider.spec.async_ is True

    assert _resolver.resolve_provider(model=Gadget, op_alias="pong").spec.async_ is True
    app.install_engines(tables=(Gadget,))
    provider = _resolver.resolve_provider(model=Gadget, op_alias="ping")
    assert provider is not None
    assert provider.spec.async_ is True


@pytest.mark.unit
def test_canonical_factories_support_each_engine_selector():
    from tigrbl_concrete import ops

    engine = mem(async_=True)
    for name in ops.__all__:
        factory = getattr(ops, name)
        assert factory(engine=engine).engine == engine
        assert factory(engine_name="archive").engine_name == "archive"
        with pytest.raises(ValueError, match="either engine"):
            factory(engine=engine, engine_name="archive")
    with pytest.raises(TypeError):
        ops.upload(storage=engine)


@pytest.mark.unit
def test_handler_engine_alias_and_precedence():
    from tigrbl import ops

    engine = mem(async_=True)

    @engine_ctx(engine)
    async def ingest(ctx):
        pass

    assert ops.upload(alias="save", handler=ingest).engine == engine
    selected = ops.upload(alias="save", handler=ingest, engine_name="other")
    assert selected.engine is None and selected.engine_name == "other"


@pytest.mark.unit
def test_named_crud_engine_survives_install():
    from tigrbl import ops
    from tigrbl_concrete._concrete.engine_resolver import register_engine
    from tigrbl.engine.bind import install_from_objects

    provider = register_engine("read_replica_test", mem(async_=True))

    class Inventory:
        table_config = {"engine": mem(async_=False)}
        __tigrbl_ops__ = (ops.read(alias="lookup", engine_name="read_replica_test"),)

    install_from_objects(tables=(Inventory,))
    assert _resolver.resolve_provider(model=Inventory, op_alias="lookup") is provider
    assert (
        _resolver.resolve_provider(model=Inventory, op_alias="create") is not provider
    )
