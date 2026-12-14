"""Bind the same operation steps between carrier-specific ingress and egress."""

from tigrbl_atoms.atoms.sys.phase_db import enter_compiled_phase

from .atom_runs import bind_interpreter, compile_run
from .helpers import _g
from .packed_access import OPERATION_PHASES, index_operation_phases


def _boundaries(entries, operation, post):
    """Only split contiguous canonical phases. Never move a custom phase."""
    start = next(
        (
            i
            for i, row in enumerate(entries)
            if row[0] in OPERATION_PHASES or row[0] == "POST_COMMIT"
        ),
        len(entries),
    )
    end = start + len(operation) + len(post)
    if tuple(row[0] for row in entries[start:end]) != tuple(
        row[0] for row in operation + post
    ):
        return None
    return start, end


def bind_operation_chain(
    phases,
    decoded_entries,
    prepare_decoded,
    prepare_context,
    packed,
    program_id,
    hot_op_plan,
    context_type,
    check_sync,
    normalize_response,
    *,
    trace_atoms,
    compile_runs,
    boundary_steps=(),
):
    """Bind once per program. Never capture a request, session or invocation."""
    by_phase, operation, transient = index_operation_phases(phases)
    post = tuple(by_phase.get("POST_COMMIT", ()))
    interpret = bind_interpreter(
        context_type, trace_atoms, prepare_decoded, enter_compiled_phase, check_sync, _g
    )

    def link(entries, *, selected=False):
        if not entries:
            return None
        compiled = None
        if compile_runs and not trace_atoms:
            compiled = compile_run(
                entries,
                enter_compiled_phase,
                check_sync,
                prepare_decoded if selected else None,
                _g if selected else None,
            )

        async def execute(ctx, invocation=None, chains=None):
            if compiled is not None and type(ctx) is context_type:
                return await compiled(ctx, invocation, chains)
            return await interpret(ctx, entries, invocation, chains)

        return execute

    run_operation = bind_operation(link, operation, transient, post, normalize_response)

    # Decoded input substitutes only the input reader. Both paths share the
    # operation and the very same response continuation, including user hooks.
    boundaries = _boundaries(phases, operation, post)
    if boundaries is None:
        # Custom phases interleaved with operations cannot be lifted past a
        # handler. Preserve the exact declared order on the full-scope path.
        ordinary = link(phases)
        decoded = ordinary if trace_atoms else link(decoded_entries)
        egress = None
    else:
        start, end = boundaries
        ordinary = link(phases[:start])
        decoded = ordinary if trace_atoms else link(decoded_entries[:start])
        egress = link(phases[end:])

    from .rpc_boundaries import bind_rpc

    rpc = None
    if (
        boundaries is not None
        and boundary_steps
        and tuple(row[0] for row in phases[:start])
        == ("INGRESS_BEGIN", "INGRESS_PARSE", "INGRESS_DISPATCH")
        and tuple(row[0] for row in phases[end:])
        in (
            ("EGRESS_SHAPE", "EGRESS_FINALIZE"),
            ("POST_RESPONSE", "EGRESS_SHAPE", "EGRESS_FINALIZE"),
            ("EGRESS_SHAPE", "EGRESS_FINALIZE", "POST_RESPONSE"),
        )
    ):
        offset = end + int(phases[end][0] == "POST_RESPONSE")
        rpc = bind_rpc(
            boundary_steps,
            program_id,
            hot_op_plan,
            prepare_decoded,
            run_operation,
            link(phases[end:offset]),
            link(phases[offset + 2 :]),
            trace_atoms,
            link,
        )

    async def run_decoded(ctx, chains, invocation):
        if invocation is not None:
            return await run_operation(ctx, chains, invocation)
        ctx.phase = "INGRESS_BEGIN"
        hot = prepare_context(ctx, packed, program_id, hot_op_plan)
        if hot is None:
            return
        if (
            rpc is not None
            and hot.dispatch_binding_protocol
            in ("http.jsonrpc", "https.jsonrpc", "webtransport.jsonrpc")
            and hot.scope_type in ("http", "webtransport")
            and hot.program_id == program_id
            and type(hot.route_rpc_envelope) is dict
            and hot.route_rpc_envelope.get("jsonrpc") == "2.0"
            and hot.route_rpc_envelope.get("method")
            and type(hot.route_rpc_envelope.get("params")) is dict
            and hot.body_bytes is not None
        ):
            return await rpc(ctx, hot)
        ingress = (
            decoded
            if hot.route_rpc_envelope is not None and hot.body_bytes is not None
            else ordinary
        )
        if ingress is not None:
            await ingress(ctx)
        if boundaries is None:
            return
        await run_operation(ctx, None, None)
        if egress is not None:
            await egress(ctx)

    async def runner(ctx, *, phase=None):
        if phase is None:
            return await run_decoded(ctx, None, None)
        if "hot_ctx" not in ctx.temp:
            await prepare_decoded(ctx)
        await interpret(ctx, by_phase.get(phase, ()))

    runner.run_decoded = run_decoded
    return runner


def bind_operation(link, operation, transient, post, normalize_response):
    """One operation body for both existing invocation contexts and ASGI ingress."""
    full_run = link(operation, selected=True)
    transient_run = link(transient, selected=True)
    post_run = link(post, selected=True)

    async def run_operation(ctx, chains, invocation):
        # The phase adapter supplies ownership and optional phase filters.
        # A packed request already owns its database and response state.
        run = (
            transient_run
            if invocation is not None and invocation.skip_persist
            else full_run
        )
        if run is not None:
            await run(ctx, invocation, chains)
        if invocation is not None:
            invocation.phase = None
            temp = normalize_response(ctx)
            if invocation.skip_post_commit:
                return temp
        if post_run is not None:
            await post_run(ctx, invocation, chains)
        if invocation is not None:
            return temp

    return run_operation
