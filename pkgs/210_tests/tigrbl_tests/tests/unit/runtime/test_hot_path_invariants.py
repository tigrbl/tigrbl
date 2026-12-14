"""Invariants shared by the kernel, packed executor and transport atoms."""

from types import SimpleNamespace

import pytest

from tigrbl_atoms.atoms.ingress import identity
from tigrbl_atoms.atoms.transport.asgi import _asgi_webtransport as wt
from tigrbl_atoms.types import BaseCtx, OperatedCtx
from tigrbl_kernel.helpers import _merge_promoted_ctx, _run_chain
from tigrbl_kernel.ingress import resolve_ingress
from tigrbl_runtime.executors.ctx.context import _Ctx
from tigrbl_runtime.executors.ctx.hot_namespaces import _HotTemp
from tigrbl_runtime.executors.ctx.hot_state import HotCtx
from tigrbl_runtime.executors.packed.batch import _PackedBatchMixin


@pytest.mark.asyncio
async def test_shared_promotion_preserves_live_namespaces_and_result():
    class SharedBag(dict):
        def items(self):
            pytest.fail("shared entries must not be replayed")

    ctx = _Ctx(bag=SharedBag())
    ctx.temp = {"hot_ctx": HotCtx(), "route": {}}
    temp, route = ctx.temp, ctx.temp["route"]

    def mutate(current):
        current.bag.update(response={"result": 1}, result=2)
        return current

    await _run_chain(ctx, [mutate], phase="HANDLER")
    assert ctx.response.result == 2
    _merge_promoted_ctx(ctx, OperatedCtx(bag=ctx.bag, temp=temp, result=3))
    assert ctx.temp is temp and ctx.temp["route"] is route
    assert ctx.result == ctx.response.result == 3
    overlay = BaseCtx(bag={"extra": 4}, temp={"new": True})
    _merge_promoted_ctx(ctx, overlay)
    assert ctx.extra == 4 and ctx.temp == overlay.temp
    assert ctx.temp is not overlay.temp


def test_temp_only_synchronizes_projected_envelope_keys(monkeypatch):
    hot = HotCtx()
    temp = _HotTemp.from_mapping({"hot_ctx": hot})
    calls = []
    monkeypatch.setattr(_HotTemp, "_hot_ctx", lambda self: calls.append(1) or hot)
    temp["program_id"] = 0
    del temp["program_id"]
    assert not calls
    temp["jsonrpc_request_id"] = 0
    assert hot.dispatch_jsonrpc_request_id == 0
    del temp["jsonrpc_request_id"]
    assert hot.dispatch_jsonrpc_request_id is None


@pytest.mark.parametrize("enabled", [False, True])
def test_batch_policy_materialized_once_per_invocation(enabled):
    class Plan:
        reads = 0

        @property
        def batch(self):
            self.reads += 1
            return {"enabled": enabled}

    plan = Plan()
    executor = _PackedBatchMixin()
    env = SimpleNamespace(app=SimpleNamespace())
    first, second = _Ctx(), _Ctx()
    for ctx in (first, second):
        assert executor._prepare_batch(ctx, plan, env) is enabled
        assert ctx.batch_policy is ctx.temp["batch_policy"]
        assert ("batch_scheduler" in ctx.temp) is enabled
    assert plan.reads == 2
    assert first.batch_policy is not second.batch_policy
    if enabled:
        assert first.batch_scheduler is second.batch_scheduler


@pytest.mark.asyncio
async def test_preselected_channel_skips_lookup_and_error_setup():
    ctx = _Ctx()
    services = SimpleNamespace(_require_program_id_from_ctx=lambda current: 0)
    hot = HotCtx(scope_type="websocket")
    assert await resolve_ingress(services, ctx, None, None, None, hot) == 0
    assert ctx.temp["program_id"] == 0


@pytest.mark.asyncio
async def test_event_metadata_reused_only_for_current_lane(monkeypatch):
    env = SimpleNamespace(scope={"state": {}})
    state = wt._webtransport_scope_state(env)
    seen = []
    original = wt._webtransport_event_metadata

    def project(**kwargs):
        seen.append(kwargs["message"]["type"])
        return original(**kwargs)

    monkeypatch.setattr(wt, "_webtransport_event_metadata", project)
    state["hooks"] = (object(),)
    selected = []
    monkeypatch.setattr(
        wt,
        "select_webtransport_hooks",
        lambda specs, **kwargs: selected.append(kwargs["metadata"]) or (),
    )
    for lane in ("stream", "datagram"):
        message = {"type": f"webtransport.{lane}.receive"}
        metadata = wt._trace_webtransport_event(
            state, direction="receive", phase="receive", message=message
        )
        await wt._run_webtransport_hooks(
            state, {}, direction="receive", message=message, metadata=metadata
        )
        assert selected[-1] is metadata
    assert seen == [entry["type"] for entry in state["trace"]]
    assert selected[0] is not selected[1]


def test_invocation_reuses_assigned_ids_without_allocating(monkeypatch):
    carrier = {"transport_session_id": "session"}
    first = identity.invocation_identity(carrier)
    second = identity.invocation_identity(carrier)
    assert first["invocation_id"] != second["invocation_id"]
    monkeypatch.setattr(identity, "urandom", lambda size: pytest.fail("redundant random ID"))
    assert identity.invocation_identity(first) == first


def test_shared_hook_owner_is_read_once_and_rechecked_for_next_event():
    class Owner:
        reads = 0

        @property
        def hooks(self):
            self.reads += 1
            return ()

    app = Owner()
    router = Owner()
    ctx = {"app": app, "router": app}
    assert wt._iter_webtransport_hooks(ctx) == ()
    assert app.reads == 1
    ctx["router"] = router
    assert wt._iter_webtransport_hooks(ctx) == ()
    assert app.reads == 2 and router.reads == 1


def test_namespace_readers_follow_replaced_state_and_preserve_explicit_fields():
    temp = _HotTemp.from_mapping({"hot_ctx": HotCtx(route_selector="first")})
    route = temp["route"]
    route["payload"] = {}
    temp["hot_ctx"] = HotCtx(
        route_selector="second", route_program_id=0, route_payload={"n": 1}
    )
    assert route.get("selector") == "second"
    assert route["program_id"] == 0
    assert route["payload"] == {}
    assert "short_circuit" not in route
    temp["hot_ctx"].route_short_circuit = True
    assert route.get("short_circuit") is True


def test_namespace_only_misses_skip_slot_discovery(monkeypatch):
    temp = _HotTemp.from_mapping({"hot_ctx": HotCtx()})
    dispatch = temp["dispatch"]
    temp.defer_defaults({"scratch": dict})
    monkeypatch.setattr(_HotTemp, "_hot_ctx", lambda self: pytest.fail("slot lookup"))
    assert dispatch.get("unknown") is None
    assert "unknown" not in dispatch
    assert temp.get("unknown") is None
    assert "unknown" not in temp
    assert temp.get("scratch") == {}
