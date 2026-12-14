"""Lower linked canonical steps to straight-line Python at plan link time."""
from functools import partial

from tigrbl_atoms.effects import spec_for


def compile_run(entries, enter, check, prepare=None, lookup=None):
    """Emit only fixed syntax and integer indexes. All plan values stay in bindings.

    Opaque calls (including hooks) always see the published context. Phase
    capabilities are checked again after a callback installs a database.
    """
    if len(entries) > 96 or sum(len(row[2]) for row in entries) > 256:
        return None
    env = dict(enter=enter, check=check, prepare=prepare, lookup=lookup,
               assign=object.__setattr__, __builtins__={})
    lines = ["async def run(ctx, invocation=None, chains=None):", "    pass"]
    if prepare is not None:
        lines.append("    pending = invocation is not None and 'hot_ctx' not in ctx.temp")
    for i, (phase, caps, calls) in enumerate(entries):
        name = f"p{i}"
        env[name] = phase
        env[f"caps{i}"] = caps
        indent = "    "
        if prepare is not None:
            lines.extend((
                f"    if invocation is None or (chains and chains.get({name})) or lookup(chains, {name}):",
                f"        if invocation is not None and invocation.phase != {name}:",
                f"            invocation.phase = {name}",
                "            ctx.owns_tx = invocation.owns_tx",
                "        if pending:",
                f"            ctx.phase = {name}",
                "            await prepare(ctx)",
                "            pending = False",
            ))
            indent += "    "
        lines.extend(indent + line for line in (
            "bag = ctx.bag",
            "if bag is not None and bag.get('_raw_db') is bag.get('db') is None:",
            f"    assign(ctx, 'phase', {name})",
            "else:",
            f"    enter(ctx, {name}, caps{i})",
        ))
        for j, (call, suspend) in enumerate(calls):
            key = f"f{i}_{j}"
            env[key] = call
            args = "ctx"
            if type(call) is partial and len(call.args) == 1 and not call.keywords:
                env[key] = call.func
                env["d"+key] = call.args[0]
                args = f"d{key}, ctx"
            expr = f"{key}({args})"
            if suspend:
                lines.append(indent + "await " + expr)
            elif (policy := spec_for(call).compilation).inlineable and policy.lowering:
                # Only the trusted atom catalog supplies lowering functions.
                body, bindings = policy.lowering(call)
                env.update(bindings)
                lines.extend(indent + line for line in body.strip().splitlines())
            else:
                lines.append(indent + "rv = " + expr)
                lines.append(indent + f"if rv is not None: check(rv, {name})")
    code = compile("\n".join(lines), "<tigrbl-atom-run>", "exec")
    exec(code, env)
    return env["run"]


def bind_interpreter(_Ctx, trace_atoms, prepare_decoded, enter_compiled_phase, _check_sync_result, _g):
    """Keep a reference interpreter for tracing, custom contexts and long runs."""
    async def execute_entries(ctx, selected, invocation=None, chains=None):
        pending = invocation is not None and "hot_ctx" not in ctx.temp
        native = type(ctx) is _Ctx and not trace_atoms
        for phase_name, caps, calls in selected:
            if invocation is not None:
                if not (chains and chains.get(phase_name)) and not _g(
                    chains, phase_name
                ):
                    continue
                if invocation.phase != phase_name:
                    invocation.phase = phase_name
                    ctx.owns_tx = invocation.owns_tx
                if pending:
                    ctx.phase = phase_name
                    await prepare_decoded(ctx)
                    pending = False
            state = ctx.bag if native else None
            if state is not None and state.get("_raw_db") is state.get("db") is None:
                object.__setattr__(ctx, "phase", phase_name)
            else:
                enter_compiled_phase(ctx, phase_name, caps)
            for call, is_async in calls:
                rv = call(ctx)
                if is_async:
                    await rv
                elif rv is not None:
                    _check_sync_result(rv, phase_name)
    return execute_entries


def schedule_input(compiled_steps, validation_index, parse_input, validate_and_publish, normalize_phase):
    """Insert input steps without reordering pre-handler hooks or phase transitions."""
    from .core import DEFAULT_PHASE_ORDER
    from .packed_access import DIRECT_INVOKE_STEP

    phase_rank = {
        str(normalize_phase(phase)): index
        for index, phase in enumerate(DEFAULT_PHASE_ORDER)
    }

    def phase_entry(phase: str) -> int:
        rank = phase_rank[phase]
        return next(
            (index for index, step in enumerate(compiled_steps)
             if phase_rank.get(step[0], len(phase_rank)) >= rank),
            len(compiled_steps),
        )

    compiled_steps.insert(
        validation_index if validation_index is not None else phase_entry("PRE_HANDLER"),
        ("PRE_HANDLER", DIRECT_INVOKE_STEP, validate_and_publish, None, False),
    )
    compiled_steps.insert(
        phase_entry("INGRESS_PARSE"),
        ("INGRESS_PARSE", DIRECT_INVOKE_STEP, parse_input, None, True),
    )
