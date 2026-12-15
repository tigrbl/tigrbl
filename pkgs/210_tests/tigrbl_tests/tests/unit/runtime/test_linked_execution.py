"""Behavior at the compiled phase and context boundaries."""

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from tigrbl_atoms.atoms.sys import phase_db
from tigrbl_atoms.types import BaseCtx
from tigrbl_kernel.packed_access import (
    DIRECT_INVOKE_RUN_WITH_DEP,
    DIRECT_INVOKE_RUN_WITH_NONE,
    DIRECT_INVOKE_STEP,
    link_phase_steps,
)
from tigrbl_runtime.executors.ctx.context import _Ctx
from tigrbl_runtime.executors.ctx.hot_state import HotCtx
from tigrbl_runtime.executors.packed import PackedPlanExecutor
from tigrbl_ops_oltp.crud.helpers.db import _maybe_flush, _maybe_delete, _maybe_rollback


def test_context_promotion_resolves_lazy_fields_and_preserves_shadowed_keys():
    @dataclass
    class Target(BaseCtx):
        payload: object = None
        path_params: object = None

    ctx = _Ctx()
    ctx.temp = {"hot_ctx": HotCtx(route_payload={"a": 1}, path_params={"id": 0})}
    ctx.promote = None
    ctx["phase"] = "HANDLER"
    assert ctx.phase == "HANDLER" and "phase" not in ctx.bag
    promoted = ctx.promote(Target)
    assert ctx["promote"] is None and callable(ctx.promote)
    assert promoted.payload is ctx["payload"] and ctx.payload == {"a": 1}
    assert promoted.path_params == {"id": 0}
    assert promoted.bag is ctx.bag and promoted.temp is ctx.temp
    assert ctx.promote(Target, payload=False).payload is False


@pytest.mark.asyncio
async def test_linked_invocation_order_dependencies_and_repeated_phases():
    calls = []

    def sync(dep, ctx):
        calls.append((ctx.phase, dep))

    async def step(ctx):
        calls.append((ctx.phase, "async"))

    phases = tuple(
        link_phase_steps(
            [
                ("PRE_HANDLER", DIRECT_INVOKE_RUN_WITH_DEP, sync, 0, False),
                ("PRE_HANDLER", DIRECT_INVOKE_RUN_WITH_NONE, sync, "ignored", False),
                ("HANDLER", DIRECT_INVOKE_STEP, step, None, True),
                ("PRE_HANDLER", DIRECT_INVOKE_RUN_WITH_DEP, sync, 2, False),
            ]
        )
    )
    assert len(phases) == 3
    ctx = _Ctx()
    for phase, caps, entries in phases:
        phase_db.enter_compiled_phase(ctx, phase, caps)
        for fn, async_ in entries:
            if async_:
                await fn(ctx)
            else:
                fn(ctx)
    assert calls == [
        ("PRE_HANDLER", 0),
        ("PRE_HANDLER", None),
        ("HANDLER", "async"),
        ("PRE_HANDLER", 2),
    ]


@pytest.mark.asyncio
async def test_static_permissions_do_not_capture_session_or_transaction(monkeypatch):
    commits = []
    first = SimpleNamespace(commit=lambda: commits.append(1))
    second = SimpleNamespace(commit=lambda: commits.append(2))
    ctx = _Ctx.ensure(request=None, db=first)
    caps = phase_db.phase_db_capabilities("HANDLER")
    denied = phase_db.phase_db_capabilities("POST_HANDLER")
    monkeypatch.setattr(
        phase_db, "phase_db_capabilities", lambda phase: pytest.fail("relinked")
    )
    phase_db.enter_compiled_phase(ctx, "HANDLER", caps)
    with pytest.raises(RuntimeError):
        await ctx.db.commit()
    ctx.owns_tx = True
    phase_db.enter_compiled_phase(ctx, "HANDLER", caps)
    previous = ctx.db
    await ctx.db.commit()
    ctx._raw_db = second
    phase_db.enter_compiled_phase(ctx, "POST_HANDLER", denied)
    assert previous.raw is first and ctx.db.raw is second
    with pytest.raises(RuntimeError):
        await ctx.db.commit()
    phase_db.enter_compiled_phase(ctx, "HANDLER", caps)
    await ctx.db.commit()
    ctx._raw_db = None
    phase_db.enter_compiled_phase(ctx, "POST_HANDLER", denied)
    assert ctx.db is None and commits == [1, 2]


def test_cached_acquirer_respects_current_owner_and_releases_each_session():
    calls = []

    def owner(key):
        def resolve(**kwargs):
            calls.append(key)
            return SimpleNamespace(
                session=lambda: SimpleNamespace(close=lambda: calls.append(-key))
            )

        return SimpleNamespace(_tigrbl_runtime_resolve_provider=resolve)

    acquire = PackedPlanExecutor()._resolve_db_acquire(object(), 0, None)
    ctx = _Ctx()
    for key in (1, 2):
        ctx.router = owner(key)
        _, release = acquire(ctx)
        release()
    assert calls == [1, -1, 2, -2]


@pytest.mark.asyncio
@pytest.mark.parametrize("async_result", [False, True])
async def test_persistence_helpers_follow_return_value(async_result):
    calls = []

    def invoke(*args):
        calls.append(args)

    async def deferred(*args):
        invoke(*args)

    fn = deferred if async_result else invoke
    db = SimpleNamespace(flush=fn, delete=fn, rollback=fn)
    await _maybe_flush(db)
    await _maybe_delete(db, 123)
    await _maybe_rollback(db)
    assert calls == [(), (123,), ()]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant",
    [
        "plain",
        "headers",
        "payload",
        "envelope",
        "existing",
        "rpc",
        "prefix",
        "error",
        "empty",
    ],
)
async def test_native_response_bindings_match_reference_atoms(variant):
    from tigrbl_atoms.atoms.egress import linked
    from tigrbl_atoms.transport_kinds import TRANSPORT_KIND_REST
    from tigrbl_kernel.atom_runs import compile_run
    from tigrbl_typing.gw.raw import GwRawEnvelope

    def fresh():
        ctx = _Ctx()
        path = "/rpc/" if variant == "prefix" else "/items"
        scope = {"type": "http", "path": path}
        ctx.app = SimpleNamespace(jsonrpc_prefix="/rpc")
        ctx.raw = GwRawEnvelope("asgi3", scope, None, None)
        ctx.temp["hot_ctx"] = HotCtx(scope_type="http", raw_scope=scope)
        ctx.status_code = 201
        ctx.result = {} if variant == "empty" else {"ok": True}
        ctx.temp["egress"] = {"result": ctx.result}
        if variant == "headers":
            ctx.response_headers = {"X-Value": 7}
        elif variant == "payload":
            ctx.temp["response_payload"] = {"override": 1}
        elif variant == "envelope":
            ctx.temp["egress"]["envelope"] = {"meta": 2}
        elif variant == "existing":
            ctx.temp["egress"]["transport_response"] = {
                "status_code": 409,
                "body": b"conflict",
            }
        elif variant == "rpc":
            ctx.temp["hot_ctx"].route_rpc_envelope = {"jsonrpc": "2.0", "id": 0}
        elif variant == "error":
            ctx.temp["rpc_error"] = {"code": -32602, "message": "Invalid params"}
        return ctx

    expected, actual = fresh(), fresh()
    for step in (*linked.SHAPE, *linked.FINALIZE):
        step(None, expected)
    runner = compile_run(
        (
            ("EGRESS_SHAPE", None, ((linked.shape, False),)),
            ("EGRESS_FINALIZE", None, ((linked.finalize, False),)),
        ),
        None,
        None,
        native_fields=True,
        transport_kind=TRANSPORT_KIND_REST,
    )
    await runner(actual)
    assert actual.temp["egress"] == expected.temp["egress"]
    assert (
        actual.temp["hot_ctx"].egress_transport_response
        == expected.temp["hot_ctx"].egress_transport_response
    )
    assert actual.response_headers == expected.response_headers
    assert actual.status_code == expected.status_code
    assert actual.transport_response == expected.transport_response
    if variant == "plain":
        assert actual.transport_response["headers"] is not actual.response_headers
        assert (
            actual.transport_response
            is actual.temp["hot_ctx"].egress_transport_response
        )


@pytest.mark.asyncio
async def test_native_bindings_reload_after_hooks_and_between_invocations(monkeypatch):
    from functools import partial
    from tigrbl_atoms.atoms.transport import sink_bind
    from tigrbl_atoms.atoms.response import linked as response
    from tigrbl_kernel.atom_runs import compile_run

    async def replace(ctx):
        ctx.bag = {"transport_sink_index": ctx.bag["next"]}
        ctx.temp = {
            "identity": {"correlation_id": str(ctx.bag["transport_sink_index"])}
        }

    sink = partial(sink_bind._run, None)
    runner = compile_run(
        (
            ("INGRESS_PARSE", None, ((sink, False), (replace, True), (sink, False))),
            ("POST_COMMIT", None, ((response.publish, True),)),
        ),
        None,
        None,
        native_fields=True,
    )

    def unexpected(*args, **kwargs):
        pytest.fail("native execution performed dynamic context access")

    monkeypatch.setattr(_Ctx, "__getattr__", unexpected)
    for index in (0, 7):
        ctx = _Ctx(bag={"next": index, "transport_sink_index": -1})
        original = ctx.temp
        await runner(ctx)
        assert original["transport"]["sink_index"] == -1
        assert ctx.temp["transport"]["sink_index"] == index
        assert ctx.temp["transport"]["correlation_id"] == str(index)


def test_direct_context_bindings_require_exact_catalog_calls():
    from functools import partial
    from tigrbl_atoms.atoms.egress import linked
    from tigrbl_atoms.atoms.response import linked as response
    from tigrbl_atoms.atoms.transport import sink_bind
    from tigrbl_atoms.effects import context_binding
    from tigrbl_atoms.transport_kinds import TRANSPORT_KIND_JSONRPC, TRANSPORT_KIND_REST

    def wrapped(ctx):
        return linked.shape(ctx)

    assert context_binding(wrapped, False, TRANSPORT_KIND_REST) is None
    assert context_binding(linked.shape, False, TRANSPORT_KIND_JSONRPC) is None
    assert context_binding(linked.finalize, False, None) is None
    assert context_binding(linked.shape, True, TRANSPORT_KIND_REST) is None
    assert context_binding(response.publish, False, TRANSPORT_KIND_REST) is None
    dependency = partial(sink_bind._run, object())
    assert context_binding(dependency, False, TRANSPORT_KIND_REST) is None
    assert (
        context_binding(linked.shape, False, TRANSPORT_KIND_REST) is linked.shape_fields
    )
    assert (
        context_binding(linked.finalize, False, TRANSPORT_KIND_REST)
        is linked.finalize_fields
    )
