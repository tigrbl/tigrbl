from __future__ import annotations

from tigrbl_atoms.types import PHASE_SEQUENCE
from tigrbl_kernel.packed_selectors import PackedSelectors

from ._shared import (
    Any,
    ClassVar,
    ExecutorBase,
    KernelPlan,
    Mapping,
    PackedKernel,
    _CompiledParamPlan,
    _Ctx,
)
from .batch import _PackedBatchMixin
from .hot_access import _PackedHotAccessMixin
from .input_extract import _PackedInputExtractMixin
from .input_compile import _PackedInputCompileMixin
from .hot_context import _PackedHotContextMixin
from .request_select import _PackedRequestSelectMixin
from .route_select import _PackedRouteSelectMixin
from .segments import _PackedSegmentsMixin
from .runner_resolve import _PackedRunnerResolveMixin
from .error_edges import _PackedErrorEdgesMixin
from .execute import _PackedExecuteMixin


class PackedPlanExecutor(
    _PackedBatchMixin,
    _PackedHotAccessMixin,
    _PackedInputExtractMixin,
    _PackedInputCompileMixin,
    _PackedHotContextMixin,
    _PackedRequestSelectMixin,
    _PackedRouteSelectMixin,
    _PackedSegmentsMixin,
    _PackedRunnerResolveMixin,
    _PackedErrorEdgesMixin,
    _PackedExecuteMixin,
    ExecutorBase,
):
    """Executes packed kernel plans via kernel-attached packed execution hooks."""

    name: ClassVar[str] = "packed"
    supports_linked_http = True
    _resident_batch_scheduler: ClassVar[Any | None] = None
    _PHASE_EXECUTION_ORDER: ClassVar[tuple[str, ...]] = PHASE_SEQUENCE

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._program_segments_cache: dict[
            tuple[int, int], tuple[tuple[int, ...], tuple[int, ...]]
        ] = {}
        self.selectors = PackedSelectors()
        self._opview_cache: dict[tuple[int, int], Any] = {}
        self._segment_steps_cache: dict[int, tuple[tuple[int, ...], ...]] = {}
        self._segment_runners_cache: dict[int, tuple[Any, ...]] = {}
        self._program_error_segments_cache: dict[
            tuple[int, int], tuple[tuple[int, ...], Mapping[str, tuple[int, ...]]]
        ] = {}
        self._program_runner_cache: dict[tuple[int, ...], Any] = {}
        self._program_runner_mode_cache: dict[tuple[int, int, int], Any] = {}
        self._db_acquire_cache: dict[tuple[int, int], Any] = {}
        self._param_shape_decode_strategy_cache: dict[
            tuple[int, int, int], tuple[int, tuple[tuple[int, str, int, int], ...]]
        ] = {}
        self._compiled_param_plan_cache: dict[
            tuple[int, int, int], _CompiledParamPlan
        ] = {}
        self._model_row_serializer_cache: dict[type[Any], tuple[str, ...]] = {}

    def _build_python_packed_executor(self, packed: PackedKernel):
        async def _executor(kernel: Any, env: Any, ctx: _Ctx, plan: KernelPlan) -> None:
            del kernel
            await self._execute_packed(env, ctx, plan, packed)

        return _executor

    def _build_numba_packed_executor(self, packed: PackedKernel):
        if not packed.route_to_program:
            return None
        try:
            from numba import njit
        except Exception:
            return None

        route_to_program = packed.route_to_program

        @njit(cache=True)
        def _dispatch(proto_id: int, selector_id: int) -> int:
            if proto_id < 0 or selector_id < 0:
                return -1
            if proto_id >= len(route_to_program):
                return -1
            row = route_to_program[proto_id]
            if selector_id >= len(row):
                return -1
            return row[selector_id]

        def _executor(proto_id: int, selector_id: int) -> int:
            return int(_dispatch(int(proto_id), int(selector_id)))

        return _executor


__all__ = ["PackedPlanExecutor"]
