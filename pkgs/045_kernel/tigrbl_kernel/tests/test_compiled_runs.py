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
