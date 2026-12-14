import asyncio


def test_hooked_rpc_binding_and_result_parity(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    from tigrbl_execution_ladder import build_app, exchange, Probe
    from tigrbl_atoms.atoms.transport import asgi_channel

    seen = []
    identities = []
    original = asgi_channel.prepare_transport_identity

    def observe(scope, **kwargs):
        identities.append(scope["type"])
        return original(scope, **kwargs)

    monkeypatch.setattr(asgi_channel, "prepare_transport_identity", observe)

    async def hook(ctx):
        assert ctx.model is Probe and ctx.op == "create" and ctx.target == "create"
        assert ctx.binding == ctx.opmeta_index and isinstance(ctx.binding, int)
        seen.append(ctx)

    async def run():
        app = build_app()
        hooks = app.tables["Probe"].hooks.create
        hooks.PRE_HANDLER = [*hooks.PRE_HANDLER, hook]
        for carrier in ("rpc", "ws_persistent", "wt_persistent"):
            await exchange(app, carrier, count=1 if carrier == "rpc" else 3)

    asyncio.run(run())
    assert len({id(ctx) for ctx in seen}) == 7
    assert identities.count("http") == 1


def test_atom_tracing_records_each_rpc_only_when_enabled(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "benchmarks"))
    from tigrbl_execution_ladder import build_app, exchange

    async def run(enabled):
        app = build_app()
        events = []

        def capture(kind, source, details):
            events.append((kind, details.get("invocation_id")))

        app.trace_sink = app.runtime.trace_sink = capture
        app.trace_atoms = app.runtime.trace_atoms = enabled
        for carrier in ("rpc", "ws_persistent", "wt_persistent"):
            events.clear()
            count = 1 if carrier == "rpc" else 3
            await exchange(app, carrier, count=count)
            calls = {key for kind, key in events if kind == "Invocation"}
            atoms = {key for kind, key in events if kind == "Atom"}
            assert len(calls) == count and None not in calls
            assert atoms == (calls if enabled else set()), carrier

    asyncio.run(run(False))
    asyncio.run(run(True))
