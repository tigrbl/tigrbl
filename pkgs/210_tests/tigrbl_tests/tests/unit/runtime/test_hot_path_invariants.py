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


@pytest.mark.parametrize("websocket, size", [(False, 40), (True, 72)])
@pytest.mark.parametrize("inherited_trace", [False, True])
def test_fresh_invocation_uses_one_entropy_request(monkeypatch, websocket, size, inherited_trace):
    from uuid import UUID
    from tigrbl_atoms.atoms.ingress import identity

    calls = []

    def entropy(length):
        calls.append(length)
        return bytes(range(length))

    monkeypatch.setattr(identity, "urandom", entropy)
    source = {"trace_id": "trace", "span_id": "parent"} if inherited_trace else {}
    if not inherited_trace:
        size += 16
    result = identity.invocation_identity(source, websocket=websocket)
    assert calls == [size]
    if inherited_trace:
        assert result["parent_span_id"] == "parent"
        assert result["trace_id"] == "trace"
    else:
        assert "parent_span_id" not in result
        assert UUID(hex=result["trace_id"]).version == 4
    assert result["span_id"] == bytes(range(size - 8, size)).hex()
    fields = ["invocation_id", "attempt_id"]
    if websocket:
        fields.extend(["correlation_id", "request_id"])
    assert all(UUID(hex=result[key]).version == 4 for key in fields)
    assert len({result[key] for key in fields}) == len(fields)
    assert source == ({"trace_id": "trace", "span_id": "parent"} if inherited_trace else {})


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


def _plain_invocation():
    from tigrbl_atoms.atoms.storage.to_stored import bind_plain_storage
    from tigrbl_atoms.atoms.wire.plain_output import bind

    view = SimpleNamespace(
        paired_index={},
        to_stored_transforms=(),
        schema_out=SimpleNamespace(fields=(), by_field={}, expose=()),
        refresh_hints=(),
    )
    hot = HotCtx(
        slot_field_names=("n",),
        assembled_slot_values=[42],
        assembled_slot_present=bytearray([1]),
        virtual_slot_values=[None],
        virtual_slot_present=bytearray([0]),
    )
    ctx = _Ctx(temp={"schema_in": {}, "hot_ctx": hot})
    ctx.opview = view
    ctx.model = int
    ctx.result = {"n": 42}
    bind_plain_storage(view)(ctx)
    return ctx, bind(view)


def test_plain_output_leaves_scratch_deferred_and_invocation_local():
    first, publish = _plain_invocation()
    second, other = _plain_invocation()
    publish(first)
    other(second)
    for ctx in (first, second):
        assert "emit_aliases" in ctx.temp
        assert "response_extras" in ctx.temp
        assert not dict.__contains__(ctx.temp, "emit_aliases")
        assert not dict.__contains__(ctx.temp, "response_extras")
        assert ctx.temp["hot_ctx"].assembled_values_view is None
    first.temp["emit_aliases"]["pre"].append("first")
    first.temp["response_extras"]["key"] = True
    assert second.temp.get("emit_aliases") == {"pre": [], "post": [], "read": []}
    assert second.temp["response_extras"] == {}
    assert first.temp["assembled_values"] == {"n": 42}


@pytest.mark.parametrize("key,value", [
    ("response_extras", {"custom": True}),
    ("emit_aliases", {"pre": ["custom"], "post": [], "read": []}),
])
def test_plain_output_observes_hook_writes_to_pending_defaults(monkeypatch, key, value):
    from tigrbl_atoms.atoms.wire import plain_output

    ctx, publish = _plain_invocation()
    observed = []
    monkeypatch.setattr(plain_output, "STEPS", (lambda _, c: observed.append(c.temp[key]),))
    ctx.temp[key] = value
    publish(ctx)
    assert observed == [value]
    assert observed[0] is value


def test_schema_snapshot_preserves_caller_isolation_and_cached_mapping():
    from types import MappingProxyType
    from tigrbl_atoms.atoms.schema.collect_in import _run

    original = {"fields": ("n",)}
    ctx = _Ctx()
    ctx.schema_in = original
    _run(None, ctx)
    snapshot = ctx.temp["schema_in"]
    assert snapshot == original and snapshot is not original
    snapshot["extra"] = 1
    _run(None, ctx)
    assert ctx.temp["schema_in"] is snapshot
    assert "extra" not in original
    ctx.temp["schema_in"] = MappingProxyType(original)
    _run(None, ctx)
    assert type(ctx.temp["schema_in"]) is dict


def test_context_only_consumes_an_explicitly_owned_seed():
    seed = {"temp": {"custom": 1}, "env": object(), "value": 42}
    ctx = _Ctx.ensure(request=None, db=None, seed=seed)
    assert ctx.bag is not seed
    assert ctx.env is seed["env"]
    assert ctx.temp is not seed["temp"]
    owned = seed.copy()
    ctx = _Ctx.ensure(request=None, db=None, seed=owned, _owned_seed=True)
    assert ctx.bag is owned
    assert owned == {"value": 42}
    assert ctx.temp["custom"] == 1


def test_projection_replays_an_existing_lazy_namespace():
    from tigrbl_runtime.executors.packed.hot_context import _PackedHotContextMixin

    temp = _HotTemp.from_mapping({"hot_ctx": HotCtx(route_selector="from-hook")})
    route = temp["route"]
    assert not dict.__contains__(route, "selector")
    fresh = HotCtx()
    _PackedHotContextMixin._sync_hot_from_temp(temp, fresh)
    assert fresh.route_selector == "from-hook"


def test_uninitialized_context_has_no_extension_fields():
    ctx = _Ctx.__new__(_Ctx)
    assert not hasattr(ctx, "bag")
    assert not hasattr(ctx, "custom")
