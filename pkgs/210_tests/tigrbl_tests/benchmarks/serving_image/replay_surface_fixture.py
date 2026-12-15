"""Representative resource, transport and lifecycle app for saved-plan replay."""

import asyncio
from pathlib import Path

from tigrbl import HTTPException, Request, TableBase, TigrblApp, hook_ctx
from tigrbl._spec import AppSpec, EngineSpec, OpSpec, PathSpec, RouterSpec, TableSpec
from tigrbl.types import Column, Integer, String
from tigrbl_core._spec import JsonRpcFramingSpec, TextFramingSpec, WebTransportBindingSpec, WsBindingSpec
from tigrbl_kernel.trace import Timeline


events = []
timeline = Timeline()


def dependency():
    events.append("dependency")


def authorize_create(request: Request):
    events.append("security")
    if request.headers.get("x-probe-access") != "allow":
        raise HTTPException(status_code=403, detail="Denied")


class ReplayRecord(TableBase):
    __tablename__ = "replay_record"
    __allow_unmapped__ = True
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    __tigrbl_ops__ = (
        OpSpec(alias="create", target="create", deps=(dependency,), secdeps=(authorize_create,)),
    )

    @hook_ctx(ops="create", phase="PRE_HANDLER")
    async def before(cls, ctx):
        events.append("before")

    @hook_ctx(ops="create", phase="PRE_COMMIT")
    async def reject_before_commit(cls, ctx):
        events.append("pre_commit")
        if ctx["payload"]["name"] == "rollback":
            raise HTTPException(status_code=409, detail="Rejected after write")

    @hook_ctx(ops="create", phase="POST_COMMIT")
    async def committed(cls, ctx):
        events.append("committed")


class SocketRecord(TableBase):
    __tablename__ = "replay_socket_record"
    __allow_unmapped__ = True
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)


async def transport_echo(ctx):
    event = ctx["channel_message"]
    return "echo:" + event["data"].decode()


async def transport_control(ctx):
    return "control reply"


async def build():
    path = "/socket"
    table = TableSpec(
        name="SocketRecord", model_ref=f"{__name__}:SocketRecord",
        ops=(OpSpec(
            alias="create", target="create", arity="collection",
            bindings=(WsBindingSpec(proto="ws", path=path, framing=JsonRpcFramingSpec()),),
        ),),
    )
    application = TigrblApp.from_spec(
        AppSpec(
            engines=(EngineSpec(name="replay", kind="sqlite", memory=True, async_=False),),
            engine_name="replay",
            routers=(RouterSpec(
                name="socket", paths=(PathSpec(path=path, kind="ws-jsonrpc", tables=(table,)),),
            ),),
        ),
        trace_sink=timeline.add,
        trace_atoms=True,
    )
    application.include_table(ReplayRecord)
    await application.initialize()
    application.attach_diagnostics(prefix="/diagnostics")
    application.mount_static(directory=Path(__file__).with_name("replay_assets"), path="/assets")
    application.add_route(
        "/transport", transport_control, methods=("POST",),
        tigrbl_binding=WebTransportBindingSpec(
            proto="webtransport", path="/transport", profile="bidi_stream",
            inner_framing=JsonRpcFramingSpec(), rpc_method="Control.echo",
        ),
        tigrbl_exchange="bidirectional_stream",
    )
    application.add_route(
        "/transport", transport_echo, methods=("POST",),
        tigrbl_binding=WebTransportBindingSpec(
            proto="webtransport", path="/transport", profile="datagram",
            inner_framing=TextFramingSpec(),
        ),
        tigrbl_exchange="datagram",
    )
    return application


app = asyncio.run(build())
