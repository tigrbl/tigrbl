import asyncio
from types import SimpleNamespace

import pytest

from tigrbl_atoms.effects import effects_for
from tigrbl_atoms.atoms.egress import linked
from tigrbl_kernel.atom_runs import compile_run


class Context:
    def __init__(self):
        self.bag = {}
        self.temp = {}
        self.events = []


def test_unknown_effects_are_barriers():
    assert not effects_for(lambda ctx: None).fusible
    assert effects_for(linked.shape).fusible


def _enter(ctx, phase, caps):
    ctx.events.append(("db", caps))
    ctx.phase = phase


def _check(result, phase):
    raise TypeError(phase)


@pytest.mark.parametrize("error", [None, ValueError, asyncio.CancelledError])
def test_order_and_exception_edges(error):
    def first(ctx):
        ctx.events.append(ctx.phase)
        ctx.bag["db"] = object()

    async def hook(ctx):
        await asyncio.sleep(0)
        ctx.events.append(ctx.phase)
        if error:
            raise error()
        ctx.result = 123

    def last(ctx):
        ctx.events.append(ctx.result)

    phases = (("one", 1, ((first, False),)),
              ("two", 2, ((hook, True), (last, False))))
    run = compile_run(phases, _enter, _check)
    ctx = Context()
    if error:
        with pytest.raises(error):
            asyncio.run(run(ctx))
    else:
        asyncio.run(run(ctx))
    assert ctx.events == ["one", ("db", 2), "two"] + ([] if error else [123])


def test_untrusted_labels_and_sync_contract():
    label = "phase'\nraise AssertionError"
    run = compile_run(((label, 0, ((lambda ctx: 1, False),)),), _enter, _check)
    with pytest.raises(TypeError) as exc:
        asyncio.run(run(Context()))
    assert exc.value.args == (label,)


def test_invocation_respects_missing_phases_and_prepares_only_once():
    async def prepare(ctx):
        ctx.events.append("prepared")

    def step(ctx):
        ctx.events.append(ctx.phase)

    phases = tuple((p, 0, ((step, False),)) for p in ("a", "b", "b"))
    run = compile_run(phases, _enter, _check, prepare, dict.get)
    ctx = Context()
    inv = SimpleNamespace(phase=None, owns_tx=True)
    asyncio.run(run(ctx, inv, {"a": False, "b": True}))
    assert ctx.events == ["prepared", "b", "b"]
    assert ctx.owns_tx and inv.phase == "b"


@pytest.mark.parametrize("custom", [False, True])
def test_compiled_matches_interpreter_with_dependency_and_mutation(custom):
    from functools import partial
    from tigrbl_kernel.atom_runs import bind_interpreter

    def read(dependency, ctx):
        ctx.events.append((ctx.phase, dependency))
        ctx.payload = {"n": dependency}

    async def change(ctx):
        ctx.payload["n"] += 1
        ctx.bag["db"] = "hook"
        ctx.phase = "user"

    def publish(ctx):
        ctx.events.append((ctx.phase, ctx.payload["n"]))

    phases = (("input", 1, ((partial(read, 4), False), (change, True))),
              ("output", 2, ((publish, False),)))
    compiled = compile_run(phases, _enter, _check)
    interpreter = bind_interpreter(Context, custom, None, _enter, _check, dict.get)
    expected, actual = Context(), Context()
    asyncio.run(interpreter(expected, phases))
    asyncio.run(compiled(actual))
    if not custom:
        assert expected.events == actual.events
    else:
        assert expected.events[0] == ("db", 1)
        assert expected.events[1:] == actual.events
    assert actual.events == [("input", 4), ("db", 2), ("output", 5)]


def test_large_run_falls_back_without_generating_code():
    assert compile_run((("input", 0, ()),) * 97, _enter, _check) is None


@pytest.mark.parametrize("compiled", [True, False])
def test_kernel_keeps_custom_interleaved_steps_in_place(compiled):
    from tigrbl_kernel.operation_chain import bind_operation_chain

    labels = ("INGRESS_PARSE", "PRE_HANDLER", "CUSTOM", "HANDLER", "POST_COMMIT", "EGRESS_SHAPE")

    def step(name):
        def run(ctx):
            ctx.events.append(name)
        return run

    entries = tuple((name, None, ((step(name), False),)) for name in labels)
    hot = SimpleNamespace(route_rpc_envelope=None, body_bytes=None)
    runner = bind_operation_chain(
        entries, entries, None, lambda *_: hot, None, 0, None,
        Context, _check, None, trace_atoms=False, compile_runs=compiled,
    )
    ctx = Context()
    asyncio.run(runner(ctx))
    assert ctx.events == list(labels)


def test_dead_writes_respect_effects_and_opaque_observers():
    from dataclasses import replace
    from tigrbl_atoms.effects import http_projection_effects
    from tigrbl_kernel.atom_runs import prune_dead_writes

    local = next(iter(http_projection_effects().values()))
    effects = {
        "seed": replace(local, reads=(), writes=("seed",)),
        "copy": replace(local, reads=("seed",), writes=("output",)),
        "replace": replace(local, reads=(), writes=("output",)),
        "io": replace(local, performs_io=True),
        "error": replace(local, may_raise=True),
        "await": replace(local, may_suspend=True),
        "order": replace(local, requires_ordering=True),
    }
    chain = ["seed", "copy"]
    assert prune_dead_writes(chain, effects.get, ()) == []
    assert prune_dead_writes(chain, effects.get, ("output",)) == chain
    assert prune_dead_writes(chain + ["replace"], effects.get, ("output",)) == ["replace"]
    assert prune_dead_writes(chain + ["hook"], effects.get, ()) == chain + ["hook"]
    barriers = ["io", "error", "await", "order"]
    assert prune_dead_writes(barriers, effects.get, ()) == barriers


def test_empty_compiled_phase_never_enters_db_or_prepares_input():
    async def prepare(ctx):
        pytest.fail("empty phase tried to prepare input")

    ctx = Context()
    ctx.bag["db"] = object()
    run = compile_run((("unused", 1, ()),), _enter, _check, prepare, dict.get)
    invocation = SimpleNamespace(phase=None, owns_tx=True)
    asyncio.run(run(ctx, invocation, {"unused": True}))
    assert not ctx.events
    assert invocation.phase is None


def test_program_bindings_are_plan_local_and_include_linear_operations():
    from tigrbl_kernel.packed_selectors import PackedSelectors

    selectors = PackedSelectors()
    op = SimpleNamespace(requires_db=False, tx_scope="none", program_hot_runner_id=1)
    packed = SimpleNamespace(hot_op_plans=(op,))
    binding = selectors.program(packed, 0)
    assert not binding.needs_db
    assert selectors.program(packed, 0) is binding
    replacement = SimpleNamespace(hot_op_plans=(SimpleNamespace(requires_db=True),))
    assert selectors.program(replacement, 0).needs_db
    assert selectors.program(replacement, 0) is not binding
