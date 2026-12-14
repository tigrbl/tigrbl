"""Parity checks for linked RPC operation phases and their fallbacks."""

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("request_id", [0, None, "a", ...])
@pytest.mark.parametrize("variant", ["plain", "headers", "error", "existing", "empty"])
def test_linked_egress_matches_individual_atoms(request_id, variant):
    from tigrbl_atoms.atoms.egress import linked
    from tigrbl_runtime.executors.ctx.context import _Ctx

    def project(fused):
        envelope = {"jsonrpc": "2.0", "method": "probe"}
        if request_id is not ...:
            envelope["id"] = request_id
        ctx = _Ctx()
        ctx.result = None if variant == "empty" else {"answer": 42}
        ctx.status_code = 201
        ctx.temp["route"] = {"rpc_envelope": envelope}
        if variant == "headers":
            ctx.response_headers = {"X-Probe": 4}
        if variant == "error":
            ctx.temp["rpc_error"] = {"code": -32602, "message": "Invalid params"}
        if variant == "existing":
            ctx.temp["egress"] = {
                "transport_response": {"status_code": 400, "body": {}}
            }
        if fused:
            linked.shape(ctx)
            linked.finalize(ctx)
        else:
            for step in (*linked.SHAPE, *linked.FINALIZE):
                step(None, ctx)
        return (
            ctx.temp,
            ctx.status_code,
            ctx.transport_response,
            ctx.response_headers,
            ctx.result,
        )

    assert project(True) == project(False)


def test_intervening_hook_prevents_response_fusion():
    from tigrbl_atoms.atoms.egress import linked
    from tigrbl_kernel.packed_access import (
        DIRECT_INVOKE_RUN_WITH_NONE,
        link_phase_steps,
    )

    def hook(_, ctx):
        ctx.response_headers = {"X-Probe": "yes"}

    steps = [
        ("EGRESS_SHAPE", DIRECT_INVOKE_RUN_WITH_NONE, call, None, False)
        for call in (*linked.SHAPE[:2], hook, *linked.SHAPE[2:])
    ]
    [(phase, _, calls)] = link_phase_steps(steps, SimpleNamespace())
    assert phase == "EGRESS_SHAPE"
    assert [call.func for call, _ in calls] == [s[2] for s in steps]


def test_cached_batch_policy_cannot_leak_between_invocations():
    from tigrbl_kernel.models import HotOpPlan
    from tigrbl_runtime.executors.packed.batch import _PackedBatchMixin

    plan = HotOpPlan()
    runner = _PackedBatchMixin()
    first, second = SimpleNamespace(temp={}), SimpleNamespace(temp={})
    assert not runner._prepare_batch(first, plan, None)
    first.batch_policy["enabled"] = True
    assert not runner._prepare_batch(second, plan, None)
    assert second.temp["batch_policy"] is second.batch_policy
    assert not second.batch_policy["enabled"]


def test_optional_provider_rechecks_registry_and_respects_wrapped_acquire(monkeypatch):
    from functools import wraps

    from tigrbl_concrete._concrete import engine_resolver as resolver
    from tigrbl_runtime.executors.packed.error_edges import _PackedErrorEdgesMixin

    runner = _PackedErrorEdgesMixin()
    runner._db_acquire_cache = {}
    owner = SimpleNamespace(_tigrbl_runtime_acquire_db=resolver.acquire)
    ctx = {"app": owner}
    current = None
    monkeypatch.setattr(resolver, "resolve_provider", lambda **kw: current)
    acquire = runner._resolve_db_acquire(object(), 0, SimpleNamespace(alias="probe"))
    assert acquire._optional_acquire(ctx) is None
    with pytest.raises(RuntimeError, match="No database provider"):
        resolver.acquire(op_alias="probe")
    db = object()
    current = SimpleNamespace(session=lambda: db)
    assert acquire._optional_acquire(ctx)[0] is db

    @wraps(resolver.acquire)
    def custom(**kw):
        return "custom", None

    owner._tigrbl_runtime_acquire_db = custom
    assert acquire._optional_acquire(ctx)[0] == "custom"


def test_method_cache_scoped_to_plan_endpoint_and_method():
    from tigrbl_kernel.models import KernelPlan
    from tigrbl_kernel.packed_selectors import PackedSelectors

    def plan(index):
        return KernelPlan(
            proto_indices={
                "http.jsonrpc": {
                    "endpoints": {
                        "default": {"probe": {"meta_index": index}},
                        "other": {"probe": {"meta_index": index + 1}},
                    }
                }
            }
        )

    selectors = PackedSelectors()
    first = plan(2)
    assert selectors.jsonrpc_method(first, "default", "probe")[0] == 2
    assert selectors.jsonrpc_method(first, "default", "absent") is None
    assert selectors.jsonrpc_method(first, "other", "probe")[0] == 3
    assert selectors.jsonrpc_method(plan(10), "other", "probe")[0] == 11


def test_plain_response_normalization_preserves_response_and_converts_nested_keys():
    from tigrbl_runtime.executors._invoke_support import _normalize_result_payload
    from tigrbl_runtime.executors.ctx.context import _Ctx

    mapping = _Ctx._plain_result_type
    response = mapping(status_code=302, body=b"")
    assert _normalize_result_payload(response) is response
    assert _normalize_result_payload(mapping({2: (mapping({1: "ok"}),)})) == {
        "2": [{"1": "ok"}]
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("chunks", [[b"abc"], [b"a", b"bc"], [b"", b"abc"]])
async def test_request_body_available_before_operation_hooks(chunks):
    from tigrbl_atoms.packed_inputs import ensure_body_bytes

    messages = iter(
        {"type": "http.request", "body": part, "more_body": i < len(chunks) - 1}
        for i, part in enumerate(chunks)
    )

    async def receive():
        return next(messages)

    ctx = SimpleNamespace()
    hot = SimpleNamespace(body_bytes=None, scope_type="http", raw_receive=receive)
    assert await ensure_body_bytes(ctx, hot) == b"abc"
    assert ctx.body == hot.body_bytes == hot.body_view.tobytes()
    assert await ensure_body_bytes(ctx, hot) == ctx.body
