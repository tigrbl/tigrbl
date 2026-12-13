"""Compare a single compiled operation across ASGI carriers and isolated controls.

For WebTransport JSON-RPC run this script with --carrier wt --carrier wt_persistent.
Repeat with --hooks to measure a PRE_HANDLER hook. Each persistent block shares
one session and one bidirectional stream across --iterations sequential records.
Timings include ASGI setup, disconnect and response checks, with no network I/O.

Run as a standalone module in the benchmark environment. Optional
TIGRBL_BENCH_POSTGRES_URL must point at a disposable synchronous database.
Only a connection-local temporary table is used.
"""

import argparse
import asyncio
import json
import os
from statistics import median
from time import perf_counter_ns

from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from tigrbl import TableBase, TigrblApp
from tigrbl_core._spec import (
    HttpRestBindingSpec,
    HttpJsonRpcBindingSpec,
    JsonRpcFramingSpec,
    OpSpec,
    WebTransportBindingSpec,
    WsBindingSpec,
)
from tigrbl.types import Column, Integer, String
from tigrbl_atoms.atoms.framing import encode_jsonrpc_record
from tigrbl_runtime.executors.ctx.context import _Ctx


class Payload(BaseModel):
    name: str


DATA = {"name": "probe"}
METHOD = "Probe.create"


async def operation(ctx):
    return DATA.copy()


class Probe(TableBase):
    __tablename__ = "ladder_probe"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    __tigrbl_ops__ = (
        OpSpec(
            alias="create",
            target="create",
            handler=operation,
            tx_scope="none",
            bindings=(
                HttpRestBindingSpec(
                    proto="http.rest", methods=("POST",), path="/probes"
                ),
                HttpJsonRpcBindingSpec(proto="http.jsonrpc", rpc_method=METHOD),
                WsBindingSpec(proto="ws", path="/ws", framing=JsonRpcFramingSpec()),
                WebTransportBindingSpec(
                    path="/wt",
                    profile="bidi_stream",
                    inner_framing=JsonRpcFramingSpec(),
                    rpc_method=METHOD,
                ),
            ),
        ),
    )


CARRIERS = ("rest", "rpc", "ws", "ws_persistent", "wt", "wt_persistent", "direct")


async def exchange(app, carrier, *, count=1, separate_streams=False):
    """Use one ASGI scope per exchange and optionally a fresh bidi stream per WT record."""
    if (
        carrier not in CARRIERS
        or count < 0
        or (separate_streams and carrier != "wt_persistent")
        or (count != 1 and not carrier.endswith("_persistent"))
    ):
        raise ValueError("Only persistent carriers accept multiple calls")
    rpc = {"jsonrpc": "2.0", "id": 1, "method": METHOD, "params": DATA}
    scope = dict(headers=[], query_string=b"", http_version="1.1")
    if carrier == "direct":
        result = await app.rpc_call(Probe, "create", DATA.copy(), db={})
        assert result == DATA
        return
    if carrier in ("wt", "wt_persistent"):
        scope.update(
            type="webtransport",
            scheme="webtransport",
            path="/wt",
            ext={
                "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
                "webtransport": {"supports_bidi_streams": True},
            },
        )
        events = [
            dict(type="webtransport.connect", session_id="s"),
            *(
                dict(
                    type="webtransport.stream.receive",
                    session_id="s",
                    stream_id=str(4 * i) if separate_streams else "4",
                    stream_direction="bidi",
                    data=encode_jsonrpc_record(dict(rpc, id=i)),
                    more=not separate_streams and i < count,
                )
                for i in range(1, count + 1)
            ),
            dict(type="webtransport.disconnect", session_id="s", code=0),
        ]
    elif carrier in ("ws", "ws_persistent"):
        scope.update(
            type="websocket", scheme="ws", path="/ws", subprotocols=["jsonrpc"]
        )
        events = [
            dict(type="websocket.connect"),
            *(
                dict(type="websocket.receive", text=json.dumps(dict(rpc, id=i)))
                for i in range(1, count + 1)
            ),
            dict(type="websocket.disconnect", code=1000),
        ]
    else:
        scope.update(
            type="http",
            scheme="http",
            method="POST",
            path="/rpc" if carrier == "rpc" else "/probes",
            headers=[(b"content-type", b"application/json")],
        )
        events = [
            dict(
                type="http.request",
                body=json.dumps(rpc if carrier == "rpc" else DATA).encode(),
                more_body=False,
            ),
            dict(type="http.disconnect"),
        ]
    pending = iter(events)
    sent = []

    async def receive():
        return next(pending)

    async def send(event):
        sent.append(event)

    await app(scope, receive, send)
    if carrier in ("wt", "wt_persistent"):
        if not count:
            assert [e["type"] for e in sent] == ["webtransport.close"], sent
            return
        assert len(sent) == count + 2
        assert sent[0]["type"] == "webtransport.accept"
        assert sent[-1]["type"] == "webtransport.close"
        for i, event in enumerate(sent[1:-1], 1):
            assert event["type"] == "webtransport.stream.send"
            assert event["session_id"] == "s" and event["stream_id"] == (
                str(4 * i) if separate_streams else "4"
            )
            if not separate_streams and i < count:
                assert event["more"] is True
            frame = event["data"]
            assert int.from_bytes(frame[:4], "big") == len(frame) - 4
            assert json.loads(frame[4:]) == {"jsonrpc": "2.0", "id": i, "result": DATA}
        return
    else:
        replies = [
            m for m in sent if m["type"] in {"http.response.body", "websocket.send"}
        ]
        if carrier == "ws_persistent":
            assert len(replies) == count
            for i, event in enumerate(replies, 1):
                assert json.loads(event.get("text") or event["bytes"]) == {
                    "jsonrpc": "2.0",
                    "id": i,
                    "result": DATA,
                }
            return
        assert len(replies) == 1, sent
        reply = json.loads(replies[0].get("text") or replies[0]["body"])
    assert reply == (
        DATA if carrier == "rest" else {"jsonrpc": "2.0", "id": 1, "result": DATA}
    ), sent


def build_app():
    from tigrbl_core._spec import AppSpec, PathSpec, TableSpec, RouterSpec
    from dataclasses import replace
    from types import SimpleNamespace

    ops = Probe.__tigrbl_ops__
    table = TableSpec(
        name="Probe",
        resource="probes",
        model_ref=f"{__name__}:Probe",
        ops=(replace(ops[0], bindings=(ops[0].bindings[2],)),),
    )
    path = PathSpec(path="/ws", kind="ws-jsonrpc", tables=(table,))
    app = TigrblApp.from_spec(
        AppSpec(
            title="Ladder",
            version="1",
            routers=(RouterSpec(name="ladder", paths=(path,)),),
        )
    )
    app.tables["Probe"].opspecs = SimpleNamespace(all=ops)
    app.mount_jsonrpc()
    return app


async def main():
    from tigrbl_atoms.atoms.sys.phase_db import bind_phase_db
    from tigrbl_kernel.helpers import _run_chain
    from tigrbl_ops_oltp.crud.ops import create as orm_create

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--blocks", type=int, default=7)
    parser.add_argument("--hooks", action="store_true")
    parser.add_argument(
        "--carrier",
        action="append",
        choices=CARRIERS,
        help="Run only the specified carriers. Repeat to compare multiple cases.",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Wait for a line on stdin before each block and signal completion on stdout for paired runs.",
    )
    args = parser.parse_args()
    if min(args.iterations, args.blocks) < 1:
        parser.error("counts must be positive")
    app = build_app()
    hits = 0

    async def hook(ctx):
        nonlocal hits
        hits += 1

    if args.hooks:
        hooks = app.tables["Probe"].hooks.create
        hooks.PRE_HANDLER = [*hooks.PRE_HANDLER, hook]
    ctx = _Ctx()
    ctx.payload = DATA
    ctx._raw_db = object()
    ctx.phase = "HANDLER"

    def atom(current):
        current.result = current.payload

    def context():
        ctx.model = Probe
        ctx.op = "create"
        ctx.result = ctx.payload
        assert ctx["result"] is DATA and ctx.model is Probe and ctx.op == "create"

    def validate():
        assert Payload.model_validate(DATA).name == "probe"

    def serialize():
        assert json.loads(json.dumps(DATA)) == DATA

    def bind():
        bind_phase_db(ctx)

    cases = {
        "python": lambda: DATA.copy(),
        "atom": lambda: atom(ctx),
        "context": context,
        "phase_bind": bind,
        "validation": validate,
        "json_roundtrip": serialize,
        "chain": lambda: _run_chain(ctx, (atom,), phase="HANDLER"),
        "chain_hook": lambda: _run_chain(ctx, (hook, atom), phase="HANDLER"),
    }

    async def measure(name, fn, asynchronous=False, *, persistent=False):
        values = []
        for block in range(args.blocks + 1):
            if args.sync:
                input()
            start = perf_counter_ns()
            if persistent:
                await fn(count=args.iterations)
            elif asynchronous:
                for _ in range(args.iterations):
                    await fn()
            else:
                for _ in range(args.iterations):
                    fn()
            if block:
                values.append((perf_counter_ns() - start) / args.iterations / 1000)
            if args.sync:
                print(name, block, flush=True)
        print(json.dumps(dict(case=name, us=median(values), blocks=values)), flush=True)

    if not args.hooks and not args.carrier:
        for name, fn in cases.items():
            await measure(name, fn, name.startswith("chain"))
    for carrier in args.carrier or CARRIERS:
        hits = 0
        await measure(
            carrier + ("_hook" if args.hooks else ""),
            lambda **kwargs: exchange(app, carrier, **kwargs),
            True,
            persistent=carrier.endswith("_persistent"),
        )
        if args.hooks:
            assert hits == args.iterations * (args.blocks + 1), (carrier, hits)
    if args.hooks or args.carrier:
        return
    for db, url in (
        ("sqlite", "sqlite://"),
        ("postgres", os.getenv("TIGRBL_BENCH_POSTGRES_URL")),
    ):
        if not url:
            continue
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                conn.execute(
                    text("CREATE TEMPORARY TABLE ladder_rows (name VARCHAR(80))")
                )
                key_type = "SERIAL" if db == "postgres" else "INTEGER"
                conn.execute(
                    text(
                        f"CREATE TEMPORARY TABLE ladder_probe (id {key_type} PRIMARY KEY, name VARCHAR(80))"
                    )
                )
                conn.commit()
                insert = text("INSERT INTO ladder_rows (name) VALUES (:name)")

                def acquire():
                    with Session(conn) as session:
                        session.connection()

                def create():
                    with Session(conn) as session, session.begin():
                        session.execute(insert, DATA)

                async def persist():
                    with Session(conn) as session, session.begin():
                        obj = await orm_create(Probe, DATA, session)
                        assert obj.id is not None and obj.name == DATA["name"]

                await measure(db + "_session", acquire)
                await measure(db + "_create", create)
                await measure(db + "_orm_create", persist, True)
                assert conn.scalar(
                    text("SELECT COUNT(*) FROM ladder_probe")
                ) == args.iterations * (args.blocks + 1)
                assert conn.scalar(
                    text("SELECT COUNT(*) FROM ladder_rows")
                ) == args.iterations * (args.blocks + 1)
        finally:
            engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
