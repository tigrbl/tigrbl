from __future__ import annotations

from tigrbl_kernel.packed_dispatch import dispatch, execute_packed, execute_selected
from tigrbl_atoms.atoms.ingress.scope_dispatch import project_scope
from tigrbl_atoms.protocol_scope import scope_type
from ..ctx.hot import HotCtx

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

        hot = None
        mapped = type(ctx) is dict or isinstance(ctx, Mapping)
        # Project a fresh channel before the compatibility views wrap its
        # namespaces. A seeded context can carry overrides and uses full sync.
        if type(ctx) is dict and type(temp := ctx.get("temp")) is dict:
            channel = temp.get("dispatch")
            if (
                type(channel) is dict
                and channel.keys()
                == {"channel_protocol", "channel_selector", "path_params"}
                and channel["channel_protocol"] == "http"
                and type(channel["channel_selector"]) is str
                and type(temp.get("route")) is dict
                and not temp["route"]
                and temp.keys() <= {"identity", "route", "dispatch"}
                and type(getattr(env, "scope", None)) is dict
                and scope_type(env.scope) == "http"
            ):
                hot = project_scope(env, HotCtx, scope_type="http")
                hot.dispatch_channel_protocol = "http"
                hot.dispatch_channel_selector = channel["channel_selector"]
                ctx = {**ctx, "temp": {**temp, "hot_ctx": hot}}
        base_ctx = _Ctx.ensure(
            request=ctx.get("request") if mapped else None,
            db=ctx.get("db") if mapped else None,
            seed=ctx,
        )
        return await dispatch(self, runtime, env, base_ctx, plan, packed_plan, fresh_http=hot)
