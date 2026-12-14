from __future__ import annotations

from tigrbl_atoms.atoms.sys.phase_db import enter_compiled_phase
from tigrbl_kernel.packed_access import link_phase_steps, index_operation_phases
from tigrbl_kernel.trace import instrument_atom

from .._invoke_support import _check_sync_result
from ._shared import (
    Any,
    PackedKernel,
    _Ctx,
    _DIRECT_INVOKE_RUN,
    _DIRECT_INVOKE_RUN_WITH_DEP,
    _DIRECT_INVOKE_RUN_WITH_NONE,
    _DIRECT_INVOKE_STEP,
    _HOT_RUNNER_COMPILED_PARAM,
    _HOT_RUNNER_LINEAR_DIRECT,
    normalize_phase,
)


class _PackedRunnerResolveMixin:
    def link_operation(self, packed, program_id):
        """Use the cached program for decoded invocations when it supports entry by phase."""
        if packed is None or not 0 <= program_id < len(packed.hot_op_plans):
            return None
        op = packed.hot_op_plans[program_id]
        if (
            self._resolve_program_hot_runner_id(packed, program_id, op)
            != _HOT_RUNNER_COMPILED_PARAM
        ):
            return None
        return self._resolve_program_runner(packed, program_id, op)

    def _resolve_program_compiled_param_runner(
        self,
        packed: PackedKernel,
        program_id: int,
        hot_op_plan: Any | None,
    ) -> Any:
        cache_key = (id(packed), program_id, _HOT_RUNNER_COMPILED_PARAM)
        cached = self._program_runner_cache.get(cache_key)
        if cached is not None:
            return cached

        if hot_op_plan is not None:
            ordered = tuple(getattr(hot_op_plan, "ordered_segment_ids", ()) or ())
            remaining = tuple(getattr(hot_op_plan, "remaining_segment_ids", ()) or ())
            compiled_param_phase_steps = tuple(
                getattr(hot_op_plan, "compiled_param_phase_steps", ()) or ()
            )
        else:
            ordered, remaining = self._resolve_segments_for_program(packed, program_id)
            compiled_param_phase_steps = ()

        phase_names = self._segment_phase_names(packed)
        step_ids_by_segment = self._resolve_segment_step_ids(packed)
        async_flags = tuple(
            1 if bool(flag) else 0
            for flag in self._hot_array(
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
            for value in self._hot_array(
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
        trace_atoms = getattr(self.runtime, "trace_atoms", False)

        def _skip_compiled_step(phase: str, atom_name: str | None) -> bool:
            nonlocal validation_index
            if (
                phase == "PRE_HANDLER"
                and validation_index is None
                and atom_name
                in {"wire.build_in", "wire.validate_in", "resolve.assemble"}
            ):
                validation_index = len(compiled_steps)
            return atom_name in skip_names

        def _append_compiled_step(
            phase_name: str,
            step: Any,
            *,
            is_async: bool,
        ) -> None:
            if bool(getattr(step, "__tigrbl_skip_in_compiled_param", False)):
                return
            direct_run = getattr(step, "__tigrbl_direct_run", None)
            if callable(direct_run):
                direct_dep = getattr(step, "__tigrbl_direct_dep", None)
                has_direct_dep = bool(getattr(step, "__tigrbl_has_direct_dep", False))
                direct_is_async = bool(getattr(step, "__tigrbl_direct_is_async", False))
                use_two_args = bool(getattr(step, "__tigrbl_use_two_args", False))
                invoke_kind = (
                    _DIRECT_INVOKE_RUN_WITH_DEP
                    if has_direct_dep
                    else (
                        _DIRECT_INVOKE_RUN_WITH_NONE
                        if use_two_args
                        else _DIRECT_INVOKE_RUN
                    )
                )
                compiled_steps.append(
                    (
                        phase_name,
                        invoke_kind,
                        instrument_atom(
                            step, direct_run, strict_sync=not direct_is_async
                        )
                        if trace_atoms
                        else direct_run,
                        direct_dep,
                        direct_is_async,
                    )
                )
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

        prepare_context = self._prepare_compiled_context
        if trace_atoms:
            prepare_context = instrument_atom(
                None,
                prepare_context,
                label="fused:compiled_context_setup",
                context_index=0,
                fixed_phase="INGRESS_BEGIN",
            )
        parse_input = self._schedule_compiled_input(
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

        from ..phase_runner import _normalize_response
        from tigrbl_kernel.helpers import _g

        phase_entries, operation, transient = index_operation_phases(phases)

        prepare_decoded, decoded_entries = self._link_decoded_input(
            phases, parse_input, prepare_context, packed, program_id, hot_op_plan
        )

        async def _runner(ctx: _Ctx, *, phase=None) -> None:
            if phase is None:
                return await run_decoded(ctx, None, None)
            if "hot_ctx" not in ctx.temp:
                await prepare_decoded(ctx)
            await execute_entries(ctx, phase_entries.get(phase, ()))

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

        async def run_decoded(ctx, chains, invocation):
            if invocation is None:
                ctx.phase = "INGRESS_BEGIN"
                hot = prepare_context(ctx, packed, program_id, hot_op_plan)
                if hot is None:
                    return
                if (
                    trace_atoms
                    or hot.route_rpc_envelope is None
                    or hot.body_bytes is None
                ):
                    return await execute_entries(ctx, phases)
                return await execute_entries(ctx, decoded_entries)
            # Keep each phase's permissions and rollback boundary, including
            # when a hook changes ctx.phase or the database handle.
            selected = transient if invocation.skip_persist else operation
            await execute_entries(ctx, selected, invocation, chains)
            invocation.phase = None
            temp = _normalize_response(ctx)
            if not invocation.skip_post_commit:
                await execute_entries(
                    ctx, phase_entries.get("POST_COMMIT", ()), invocation, chains
                )
            return temp

        _runner.run_decoded = run_decoded
        self._program_runner_cache[cache_key] = _runner
        return _runner

    def _resolve_program_runner(
        self, packed: PackedKernel, program_id: int, hot_op_plan: Any | None
    ) -> Any:
        cache_key = (id(packed), program_id)
        cached = self._program_runner_cache.get(cache_key)
        if cached is not None:
            return cached
        program_hot_runner_id = self._resolve_program_hot_runner_id(
            packed, program_id, hot_op_plan
        )
        if program_hot_runner_id == _HOT_RUNNER_COMPILED_PARAM:
            runner = self._resolve_program_compiled_param_runner(
                packed, program_id, hot_op_plan
            )
            self._program_runner_cache[cache_key] = runner
            return runner
        direct = getattr(hot_op_plan, "direct_session_runner", None)
        if callable(direct):
            return direct
        if program_hot_runner_id == _HOT_RUNNER_LINEAR_DIRECT:
            runner = self._resolve_program_linear_direct_runner(
                packed, program_id, hot_op_plan
            )
            self._program_runner_cache[cache_key] = runner
            return runner
        runners = self._resolve_segment_runners(packed)
        if hot_op_plan is not None:
            ordered = tuple(getattr(hot_op_plan, "ordered_segment_ids", ()) or ())
            remaining = tuple(getattr(hot_op_plan, "remaining_segment_ids", ()) or ())
        else:
            ordered, remaining = self._resolve_segments_for_program(packed, program_id)
        phase_names = self._segment_phase_names(packed)
        all_segment_ids = (*ordered, *remaining)

        async def _runner(ctx: _Ctx) -> None:
            temp = getattr(ctx, "temp", None)
            skip_dispatch = bool(
                isinstance(temp, dict) and temp.get("_tigrbl_hot_exact_route")
            )
            fast_direct_create = bool(
                isinstance(temp, dict) and temp.get("_tigrbl_hot_direct_create")
            )
            for seg_id in all_segment_ids:
                phase_name = str(normalize_phase(phase_names[seg_id]))
                if skip_dispatch and phase_name in {
                    "INGRESS_BEGIN",
                    "INGRESS_DISPATCH",
                }:
                    continue
                if fast_direct_create and phase_name in {
                    "POST_COMMIT",
                    "EGRESS_SHAPE",
                    "EGRESS_FINALIZE",
                    "POST_RESPONSE",
                }:
                    continue
                ctx.phase = phase_name
                await runners[seg_id](ctx)

        self._program_runner_cache[cache_key] = _runner
        return _runner

    def _resolve_program_runner_for_mode(
        self,
        packed: PackedKernel,
        program_id: int,
        hot_op_plan: Any | None,
        *,
        skip_dispatch: bool = False,
        fast_direct_create: bool = False,
    ) -> Any:
        mode = (1 if skip_dispatch else 0) | (2 if fast_direct_create else 0)
        cache_key = (id(packed), program_id, mode)
        cached = self._program_runner_mode_cache.get(cache_key)
        if cached is not None:
            return cached

        base_runner = self._resolve_program_runner(packed, program_id, hot_op_plan)
        if not skip_dispatch and not fast_direct_create:
            self._program_runner_mode_cache[cache_key] = base_runner
            return base_runner

        runners = self._resolve_segment_runners(packed)
        if hot_op_plan is not None:
            ordered = tuple(getattr(hot_op_plan, "ordered_segment_ids", ()) or ())
            remaining = tuple(getattr(hot_op_plan, "remaining_segment_ids", ()) or ())
        else:
            ordered, remaining = self._resolve_segments_for_program(packed, program_id)
        phase_names = self._segment_phase_names(packed)
        all_segment_ids = (*ordered, *remaining)

        skip_phases = set()
        if skip_dispatch:
            skip_phases.update({"INGRESS_BEGIN", "INGRESS_DISPATCH"})
        if fast_direct_create:
            skip_phases.update(
                {"POST_COMMIT", "EGRESS_SHAPE", "EGRESS_FINALIZE", "POST_RESPONSE"}
            )

        async def _runner(ctx: _Ctx) -> None:
            for seg_id in all_segment_ids:
                phase_name = str(normalize_phase(phase_names[seg_id]))
                if phase_name in skip_phases:
                    continue
                ctx.phase = phase_name
                await runners[seg_id](ctx)

        self._program_runner_mode_cache[cache_key] = _runner
        return _runner
