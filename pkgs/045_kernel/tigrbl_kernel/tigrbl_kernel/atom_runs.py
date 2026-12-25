"""Lower linked canonical steps to straight-line Python at plan link time."""
from functools import partial

from tigrbl_atoms.effects import context_binding, spec_for


def compile_run(
    entries,
    enter,
    check,
    prepare=None,
    lookup=None,
    *,
    native_fields=False,
    transport_kind=None,
):
    """Emit only fixed syntax and integer indexes. All plan values stay in bindings.

    Opaque calls (including hooks) always see the published context. Phase
    capabilities are checked again after a callback installs a database.
    """
    # Linking has already applied effect and dependency substitutions. Empty
    # compiled runs have no observer, phase permission check or pending input.
    if len(entries) > 96 or sum(len(row[2]) for row in entries) > 256:
        return None
    entries = tuple(row for row in entries if row[2])
    env = dict(enter=enter, check=check, prepare=prepare, lookup=lookup,
               assign=object.__setattr__, __builtins__={})
    lines = ["async def run(ctx, invocation=None, chains=None):", "    pass"]
    if prepare is not None:
        lines.append("    pending = invocation is not None and 'hot_ctx' not in ctx.temp")
    from tigrbl_atoms.atoms.egress import linked as egress

    previous = None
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
            "if bag is not None and '_raw_db' not in bag and 'db' not in bag:",
            f"    assign(ctx, 'phase', {name})",
            "else:",
            f"    enter(ctx, {name}, caps{i})",
        ))
        if previous is egress.shape_fields:
            lines.append(indent + "    plain_http = False")
        for j, (call, suspend) in enumerate(calls):
            adjacent, previous = previous, None
            key = f"f{i}_{j}"
            env[key] = call
            args = "ctx"
            if type(call) is partial and len(call.args) == 1 and not call.keywords:
                env[key] = call.func
                env["d"+key] = call.args[0]
                args = f"d{key}, ctx"
            if native_fields:
                bound = context_binding(call, suspend, transport_kind)
                if bound is not None:
                    # A hook or await may replace either mapping. Bind the access
                    # path once, but always load the current invocation's fields.
                    env[key] = bound
                    prefix = "await " if suspend else ""
                    args = "ctx, ctx.bag, ctx.temp"
                    if prepare is None and bound is egress.shape_fields:
                        prefix = "plain_http = "
                        previous = bound
                    elif adjacent is egress.shape_fields and bound is egress.finalize_fields:
                        args += ", plain_http"
                    lines.append(indent + f"{prefix}{key}({args})")
                    continue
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


def schedule_input(
    compiled_steps, validation_index, parse_input, validate_and_publish, normalize_phase
):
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
            (
                index
                for index, step in enumerate(compiled_steps)
                if phase_rank.get(step[0], len(phase_rank)) >= rank
            ),
            len(compiled_steps),
        )

    if validate_and_publish is not None:
        compiled_steps.insert(
            validation_index
            if validation_index is not None
            else phase_entry("PRE_HANDLER"),
            ("PRE_HANDLER", DIRECT_INVOKE_STEP, validate_and_publish, None, False),
        )
    compiled_steps.insert(
        phase_entry("INGRESS_PARSE"),
        ("INGRESS_PARSE", DIRECT_INVOKE_STEP, parse_input, None, True),
    )


def prune_dead_writes(steps, effects, required):
    """Backward liveness over one private segment. Unknown effects observe all slots."""
    live = set(required)
    kept = []
    for step in reversed(steps):
        effect = effects(step)
        if effect is None or "*" in effect.reads:
            live.add("*")
        else:
            if (
                effect.writes
                and "*" not in effect.writes
                and "*" not in live
                and live.isdisjoint(effect.writes)
                and not (
                    effect.may_raise
                    or effect.may_suspend
                    or effect.performs_io
                    or effect.mutates_external_state
                    or effect.requires_ordering
                )
            ):
                continue
            live.difference_update(effect.writes)
            live.update(effect.reads)
        kept.append(step)
    kept.reverse()
    return kept
