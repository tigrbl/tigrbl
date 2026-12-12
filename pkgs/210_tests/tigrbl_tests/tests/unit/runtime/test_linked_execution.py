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
