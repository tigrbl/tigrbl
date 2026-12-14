from __future__ import annotations

from tigrbl_kernel.packed_dispatch import dispatch, execute_packed, execute_selected

from ._shared import Any, KernelPlan, Mapping, PackedKernel, _Ctx


class _PackedExecuteMixin:
    _execute_packed = execute_packed
    _execute_selected = execute_selected

    async def invoke(
        self,
        *,
        runtime: Any,
        env: Any,
        ctx: Any,
        plan: Any,
        packed_plan: Any | None = None,
    ) -> Any:
        if not isinstance(plan, KernelPlan):
            raise TypeError("PackedPlanExecutor requires a KernelPlan instance")
        if not isinstance(packed_plan, PackedKernel):
            raise TypeError("PackedPlanExecutor requires a PackedKernel instance")

        mapped = type(ctx) is dict or isinstance(ctx, Mapping)
        base_ctx = _Ctx.ensure(
            request=ctx.get("request") if mapped else None,
            db=ctx.get("db") if mapped else None,
            seed=ctx,
        )
        return await dispatch(self, runtime, env, base_ctx, plan, packed_plan)
