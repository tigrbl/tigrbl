"""Lower a compiled parameter program to linked ingress, operation and egress atoms."""

from __future__ import annotations

from typing import Any

from tigrbl_atoms.atoms.ingress.binding_inputs import (
    prepare_decoded_request,
    prepare_request,
)
from tigrbl_atoms.atoms.response import linked as response
from tigrbl_atoms.atoms.sys import start_tx, commit_tx
from tigrbl_atoms.atoms.sys.phase_db import bind_optional_transaction
from tigrbl_typing.phases import canonicalize_phase_input as normalize_phase

from .atom_runs import schedule_input
from .models import PackedKernel
from .operation_chain import bind_operation_chain
from .packed_access import (
    DIRECT_INVOKE_RUN as _DIRECT_INVOKE_RUN,
    DIRECT_INVOKE_RUN_WITH_DEP as _DIRECT_INVOKE_RUN_WITH_DEP,
    DIRECT_INVOKE_RUN_WITH_NONE as _DIRECT_INVOKE_RUN_WITH_NONE,
    DIRECT_INVOKE_STEP as _DIRECT_INVOKE_STEP,
    link_phase_steps,
)
from .trace import instrument_atom


async def prepare_binding_input(
    services, ctx, hot, packed, program_id, op, param_shape_id, decoded
):
    """Choose binding input once before the executor populates generic slots."""
    if not decoded and hot.body_bytes is not None:
        decoded = prepare_decoded_request(services, ctx, hot)
    if not decoded or getattr(hot, "frame_value", None) is None:
        hot.transport_kind_id = services._resolve_program_transport_kind_id(
            packed, program_id, op
        )
        if not decoded:
            await prepare_request(
                services, ctx, hot, packed, program_id, param_shape_id
            )
    return decoded


def _link_decoded_input(
    services,
    context_type,
    hot_type,
    phases,
    parse_input,
    prepare_context,
    packed,
    program_id,
    op,
):
    """Preserve each hook boundary and replace only the compiled input reader."""

    shape_id = services._resolve_program_param_shape_id(packed, program_id, op)

    prepare = services._prepare_compiled_input
    publish = services._publish_route_payload

    async def prepare_decoded(ctx):
        hot = (
            dict.get(ctx.temp, "hot_ctx")
            if type(ctx) is context_type
            else ctx.temp.get("hot_ctx")
        )
        if hot is None:
            hot = hot_type(
                route_payload=ctx.get("payload"), path_params=ctx.get("path_params")
            )
            ctx.temp["hot_ctx"] = hot
            prepare_context(ctx, packed, program_id, op)
        elif not prepare_decoded_request(services, ctx, hot):
            return await parse_input(ctx)
        await prepare(
            ctx, hot, packed, program_id, op, decoded=True, param_shape_id=shape_id
        )
        publish(ctx, hot)

    entries = tuple(
        (
            phase,
            caps,
            tuple(
                (prepare_decoded if fn is parse_input else fn, flag)
                for fn, flag in calls
            ),
        )
        if phase == "INGRESS_PARSE"
        else (phase, caps, calls)
        for phase, caps, calls in phases
    )
    return prepare_decoded, entries


def link_program(
    services,
    packed,
    program_id,
    hot_op_plan,
    context_type,
    hot_type,
    check_sync,
    normalize_response,
):
    if hot_op_plan is not None:
        ordered = tuple(getattr(hot_op_plan, "ordered_segment_ids", ()) or ())
        remaining = tuple(getattr(hot_op_plan, "remaining_segment_ids", ()) or ())
        compiled_param_phase_steps = tuple(
            getattr(hot_op_plan, "compiled_param_phase_steps", ()) or ()
        )
    else:
        ordered, remaining = services._resolve_segments_for_program(packed, program_id)
        compiled_param_phase_steps = ()

    phase_names = services._segment_phase_names(packed)
    step_ids_by_segment = services._resolve_segment_step_ids(packed)
    async_flags = tuple(
        1 if bool(flag) else 0
        for flag in services._hot_array(
            packed,
            "atom_flags",
            tuple(
                getattr(packed, "atom_catalog_async_flags", ())
                or getattr(packed, "step_async_flags", ())
                or ()
            ),
        )
    )
    opcode_ids = tuple(
        int(value)
        for value in services._hot_array(
            packed,
            "atom_opcode_ids",
            tuple(getattr(packed, "atom_catalog_opcode_ids", ()) or ()),
        )
    )
    opcode_keys = tuple(getattr(packed, "atom_opcode_keys", ()) or ())
    skip_step_ids: set[int] = set()
    skip_names = {
        "ingress.transport_extract",
        "ingress.input_prepare",
        "dispatch.binding_match",
        "dispatch.binding_parse",
        "dispatch.input_normalize",
        "wire.build_in",
        "wire.validate_in",
        "resolve.assemble",
        "sys.phase_db",
    }
    for step_id, opcode_id in enumerate(opcode_ids):
        if 0 <= opcode_id < len(opcode_keys):
            if str(opcode_keys[opcode_id]) in skip_names:
                skip_step_ids.add(step_id)

    compiled_steps: list[tuple[str, int, Any, Any, bool]] = []
    validation_index: int | None = None
    step_table = packed.step_table
    trace_atoms = getattr(services.runtime, "trace_atoms", False)

    def _skip_compiled_step(phase: str, atom_name: str | None) -> bool:
        nonlocal validation_index
        if (
            phase == "PRE_HANDLER"
            and validation_index is None
            and atom_name in {"wire.build_in", "wire.validate_in", "resolve.assemble"}
        ):
            validation_index = len(compiled_steps)
        return atom_name in skip_names

    boundary_steps = []

    def _append_compiled_step(
        phase_name: str,
        step: Any,
        *,
        is_async: bool,
    ) -> None:
        if bool(getattr(step, "__tigrbl_skip_in_compiled_param", False)):
            return
        direct_run = getattr(step, "__tigrbl_direct_run", None)
        if phase_name.startswith(("INGRESS_", "EGRESS_")):
            boundary_steps.append(
                (
                    phase_name,
                    direct_run
                    if callable(direct_run)
                    and getattr(step, "__tigrbl_use_two_args", False)
                    and not getattr(step, "__tigrbl_has_direct_dep", False)
                    else step,
                )
            )
        if callable(direct_run):
            direct_dep = getattr(step, "__tigrbl_direct_dep", None)
            has_direct_dep = bool(getattr(step, "__tigrbl_has_direct_dep", False))
            direct_is_async = bool(getattr(step, "__tigrbl_direct_is_async", False))
            use_two_args = bool(getattr(step, "__tigrbl_use_two_args", False))
            invoke_kind = (
                _DIRECT_INVOKE_RUN_WITH_DEP
                if has_direct_dep
                else (
                    _DIRECT_INVOKE_RUN_WITH_NONE if use_two_args else _DIRECT_INVOKE_RUN
                )
            )
            call = direct_run
            if trace_atoms:
                call = instrument_atom(
                    step, direct_run, strict_sync=not direct_is_async
                )
                if invoke_kind == _DIRECT_INVOKE_RUN_WITH_NONE:
                    call = response.bind_guard(direct_run, call)
                    if (
                        getattr(hot_op_plan, "tx_scope", None) == "none"
                        and direct_is_async
                        and (
                            direct_run is start_tx._run or direct_run is commit_tx._run
                        )
                    ):
                        call = bind_optional_transaction(
                            call, begin=direct_run is start_tx._run
                        )
                        invoke_kind = _DIRECT_INVOKE_RUN
            compiled_steps.append(
                (phase_name, invoke_kind, call, direct_dep, direct_is_async)
            )
            return
        if getattr(hot_op_plan, "decoded_invocation", False):
            # Preserve returned values, promoted contexts and failures from
            # user steps. Catalog atoms above already publish into the context.
            from .helpers import _run_chain

            chain = (step,)

            async def user_step(ctx):
                await _run_chain(ctx, chain, phase=phase_name)

            compiled_steps.append((phase_name, _DIRECT_INVOKE_STEP, user_step, None, True))
            return
        compiled_steps.append(
            (
                phase_name,
                _DIRECT_INVOKE_STEP,
                instrument_atom(step, step, strict_sync=not is_async)
                if trace_atoms
                else step,
                None,
                is_async,
            )
        )

    if compiled_param_phase_steps:
        for phase_name, phase_steps in compiled_param_phase_steps:
            normalized_phase = str(normalize_phase(phase_name))
            for step in phase_steps:
                atom_name = getattr(step, "__tigrbl_atom_name__", None)
                if _skip_compiled_step(normalized_phase, atom_name):
                    continue
                step_is_async = bool(getattr(step, "_tigrbl_is_async", False))
                if not step_is_async:
                    marker = getattr(step, "__code__", None)
                    step_is_async = bool(getattr(marker, "co_flags", 0) & 0x80)
                _append_compiled_step(
                    normalized_phase,
                    step,
                    is_async=step_is_async,
                )
    else:
        for seg_id in (*ordered, *remaining):
            phase_name = str(normalize_phase(phase_names[seg_id]))
            for step_id in step_ids_by_segment[seg_id]:
                step = step_table[step_id]
                if step_id in skip_step_ids:
                    _skip_compiled_step(
                        phase_name, str(opcode_keys[opcode_ids[step_id]])
                    )
                    continue
                _append_compiled_step(
                    phase_name,
                    step,
                    is_async=bool(async_flags[step_id])
                    if step_id < len(async_flags)
                    else False,
                )

    prepare_context = services._prepare_compiled_context
    if trace_atoms:
        prepare_context = instrument_atom(
            None,
            prepare_context,
            label="fused:compiled_context_setup",
            context_index=0,
            fixed_phase="INGRESS_BEGIN",
        )
    parse_input = _schedule_compiled_input(
        services,
        context_type,
        packed,
        program_id,
        hot_op_plan,
        compiled_steps,
        validation_index,
        trace_atoms,
    )

    phases = tuple(
        link_phase_steps(compiled_steps, None if trace_atoms else hot_op_plan)
    )

    prepare_decoded, decoded_entries = _link_decoded_input(
        services,
        context_type,
        hot_type,
        phases,
        parse_input,
        prepare_context,
        packed,
        program_id,
        hot_op_plan,
    )
    return bind_operation_chain(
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
        trace_atoms=trace_atoms,
        compile_runs=getattr(services.runtime, "compile_atom_runs", True),
        boundary_steps=boundary_steps,
    )


def _schedule_compiled_input(
    services,
    context_type,
    packed: PackedKernel,
    program_id: int,
    hot_op_plan: Any | None,
    compiled_steps: list[tuple[str, int, Any, Any, bool]],
    validation_index: int | None,
    trace_atoms: bool,
) -> Any:
    prepare_input = services._prepare_compiled_input
    validate_input = services._compiled_validate_and_assemble
    if trace_atoms:
        prepare_input = instrument_atom(
            None,
            prepare_input,
            label="fused:compiled_input_prepare",
            context_index=0,
            fixed_phase="INGRESS_PARSE",
        )
        validate_input = instrument_atom(
            None,
            validate_input,
            label="fused:compiled_validate_and_assemble",
            context_index=0,
            fixed_phase="PRE_HANDLER",
        )

    async def parse_input(ctx: Any) -> None:
        hot = ctx.temp["hot_ctx"]
        await prepare_input(ctx, hot, packed, program_id, hot_op_plan)
        services._publish_route_payload(ctx, hot)

    transfer = getattr(hot_op_plan, "transfer", None)
    if transfer is not None and transfer.mode == "incremental":
        from tigrbl_atoms.atoms.transport.http_bytes import HttpBytes

        async def parse_input(ctx: Any) -> None:
            hot = ctx.temp["hot_ctx"]
            if hot.scope_type == "http":
                # The compiled transfer owns receive. Reuse generic path/header
                # preparation with an empty body, including dependency hooks.
                ctx["stream"] = HttpBytes(hot.raw_receive, transfer)
                hot.body_bytes = b""
            await prepare_input(ctx, hot, packed, program_id, hot_op_plan)
            services._publish_route_payload(ctx, hot)

    def validate_and_publish(ctx: Any) -> None:
        hot = ctx.temp["hot_ctx"]
        if hot.compiled_input_ready:
            plan = hot.input_plan or services._resolve_compiled_param_plan(
                ctx, packed, program_id, hot.param_shape_id
            )
            if not trace_atoms and type(ctx) is context_type:
                if validate_input(ctx, hot, plan, publish=True):
                    return
            else:
                validate_input(ctx, hot, plan)
            services._publish_compiled_payload(ctx, hot)

    schedule_input(
        compiled_steps,
        validation_index,
        parse_input,
        validate_and_publish,
        normalize_phase,
    )
    return parse_input
