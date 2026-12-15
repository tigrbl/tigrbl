from __future__ import annotations

from tigrbl_kernel.program_link import link_program

from .._invoke_support import _check_sync_result
from ._shared import (
    Any,
    PackedKernel,
    _Ctx,
    HotCtx,
    _HOT_RUNNER_COMPILED_PARAM,
    _HOT_RUNNER_LINEAR_DIRECT,
    normalize_phase,
)


class _PackedRunnerResolveMixin:
    @staticmethod
    def can_omit_http_db(owner, model):
        """Recheck the live provider on each invocation, even for a cached plan."""
        acquire = getattr(owner, "_tigrbl_runtime_acquire_db", None)
        guard = getattr(acquire, "_can_omit_acquisition", None)
        return callable(guard) and guard(owner, model) is True

    def link_http_operation(self, packed, program_id):
        # A template can use the same linked atom sequence after matching.
        # Keep its ordinary runner for fallback and other carriers.
        return link_program(
            self, packed, program_id, packed.hot_op_plans[program_id],
            _Ctx, HotCtx, _check_sync_result, None, http_only=True,
        )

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

        from ..phase_runner import _normalize_response

        _runner = link_program(
            self, packed, program_id, hot_op_plan, _Ctx, HotCtx,
            _check_sync_result, _normalize_response,
        )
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
