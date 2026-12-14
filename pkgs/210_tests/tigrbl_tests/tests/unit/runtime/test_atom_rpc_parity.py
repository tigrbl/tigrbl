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
