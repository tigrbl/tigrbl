"""Isolated kernel benchmark. Run with python canonical_atoms.py."""
import asyncio
from functools import partial
from types import SimpleNamespace
import json
import math
import statistics
import sys
import time
import tracemalloc

from tigrbl_kernel.atom_runs import bind_interpreter, compile_run


class Context:
    def __init__(self):
        self.bag = {}
        self.temp = {}
        self.value = 0


def increment(ctx):
    ctx.value += 1


async def suspend(ctx):
    await asyncio.sleep(0)
    increment(ctx)


def enter(ctx, phase, caps):
    ctx.phase = phase


def check(value, phase):
    raise AssertionError((phase, value))


async def sample(name, entries, factory, verify):
    interpreter = bind_interpreter(Context, False, None, enter, check, dict.get)
    reference = partial(interpreter, selected=entries)
    compiled = compile_run(entries, enter, check)
    rows = {}
    for label, run in (("reference", reference), ("compiled", compiled)):
        times = []
        for block in range(33):
            contexts = [factory() for _ in range(128)]
            start = time.perf_counter_ns()
            for ctx in contexts:
                await run(ctx)
            elapsed = time.perf_counter_ns() - start
            if block >= 2:
                times.append(elapsed / 128000)
            for ctx in contexts:
                verify(ctx)
        calls = 0

        def profile(frame, event, arg):
            nonlocal calls
            if event == "call":
                calls += 1

        ctx = factory()
        sys.setprofile(profile)
        try:
            await run(ctx)
        finally:
            sys.setprofile(None)
        ctx = factory()
        tracemalloc.start()
        try:
            await run(ctx)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        times.sort()
        rows[label] = dict(
            median_us=statistics.median(times),
            p95_us=times[math.ceil(.95 * len(times)) - 1],
            p99_us=times[math.ceil(.99 * len(times)) - 1],
            python_calls_including_resumes=calls, peak_bytes=peak,
        )
    return name, rows


async def main():
    results = {}
    for count in (1, 5, 10, 20, 0):
        calls = ((increment, False),) * count if count else (
            (increment, False), (suspend, True), (increment, False)
        )

        def verify(ctx):
            assert ctx.value == len(calls) and ctx.phase == "HANDLER"

        name, rows = await sample(str(count) if count else "yielding",
                                  (("HANDLER", 0, calls),), Context, verify)
        results[name] = rows

    from tigrbl_atoms.atoms.egress import linked

    def output():
        ctx = Context()
        ctx.temp = {"egress": {}, "route": {"rpc_envelope": {"jsonrpc": "2.0", "id": 42}}}
        ctx.result = {"n": 1}
        return ctx

    def verify_output(ctx):
        assert ctx.temp["egress"]["enveloped"] == {
            "jsonrpc": "2.0", "id": 42, "result": {"n": 1}
        }

    name, rows = await sample("shape", (("EGRESS_SHAPE", 0, ((linked.shape, False),)),),
                              output, verify_output)
    results[name] = rows
    from tigrbl_atoms.atoms.dispatch import op_resolve
    from tigrbl_atoms.atoms.ingress.binding_inputs import input_payload, validate_operation
    from tigrbl_atoms.transport_kinds import TRANSPORT_KIND_JSONRPC

    plan = SimpleNamespace(
        opmeta=[SimpleNamespace(alias="create", target="create", model=int)],
        opkey_to_meta={("http.jsonrpc", "probe.create"): 0},
        field_names=("n",),
    )

    def invocation():
        ctx = Context()
        ctx.plan = plan
        ctx.temp = {"dispatch": {"binding_selector": "probe.create",
                                 "binding_protocol": "http.jsonrpc"}, "route": {}}
        ctx.opview = SimpleNamespace(schema_in=SimpleNamespace(fields=("n",)))
        ctx.hot = SimpleNamespace(transport_kind_id=TRANSPORT_KIND_JSONRPC,
                                  parsed_json={"params": {"n": 1}})
        return ctx

    def inputs(ctx):
        ctx.payload = input_payload(ctx.hot, plan)
        validate_operation(ctx, ctx.hot)

    def verify_input(ctx):
        assert ctx.payload == {"n": 1}

    def verify_binding(ctx):
        assert ctx.binding == 0 and ctx.status_code == 201 and ctx.op == "create"

    for key, step, verify in (("input", inputs, verify_input),
                              ("binding", op_resolve.bind(), verify_binding)):
        name, rows = await sample(key, (("INGRESS_DISPATCH", 0, ((step, False),)),),
                                  invocation, verify)
        results[name] = rows

    def with_db():
        ctx = Context()
        ctx.bag["db"] = object()
        return ctx

    def verify_hooks(ctx):
        assert ctx.value == 3 and ctx.phase == "POST_HANDLER"

    for key, factory in (("hooked", Context), ("db_present", with_db)):
        entries = tuple((phase, 1, ((increment, False),)) for phase in
                        ("PRE_HANDLER", "HANDLER", "POST_HANDLER"))
        name, rows = await sample(key, entries, factory, verify_hooks)
        results[name] = rows
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
