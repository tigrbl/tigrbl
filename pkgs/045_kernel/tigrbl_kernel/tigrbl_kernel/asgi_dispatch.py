from __future__ import annotations
from typing import Any
from tigrbl_atoms.atoms.session.webtransport_session_plan import WebTransportSessionPlan as WebTransportSessionPlan
from tigrbl_typing.gw.raw import GwRawEnvelope
from tigrbl_atoms.atoms.ingress.identity import prepare_transport_identity
from tigrbl_atoms.atoms.transport.completion_fence import observe_http_completion
from tigrbl_atoms.atoms.ingress.asgi import (
    AsgiLifecycle as AsgiLifecycle, AsgiIngressPlan as AsgiIngressPlan,
    AsgiOperationMiss as AsgiOperationMiss, select_asgi_ingress,
    select_asgi_operation_miss as select_asgi_operation_miss, dispatch_scope,
)


class KernelAsgiApp:
    """A kernel entry point configured for one application."""

    def __init__(self, app: Any, services: Any) -> None:
        self.app = app
        self.services = services

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await dispatch_scope(self.app, scope, receive, send,
                             select=select_asgi_ingress, invoke=self.invoke)

    async def invoke(self, env: GwRawEnvelope) -> None:
        app = self.app
        plan = self.services.kernel.kernel_plan(app)
        packed_plan = getattr(plan, "packed", None)
        ctx = {
            "app": app,
            "router": app,
            "raw": env,
            "env": env,
            "kernel_plan": plan,
            "plan": plan,
            "packed_plan": packed_plan,
            "temp": {},
        }
        await execute_plan(
            self.services, env=env, ctx=ctx, plan=plan, packed_plan=packed_plan,
        )


async def execute_plan(
    services: Any,
    *,
    executor: str | None = None,
    env: Any,
    ctx: Any,
    plan: Any,
    packed_plan: Any | None = None,
) -> Any:
    scope = getattr(env, "scope", None)
    if isinstance(scope, dict):
        identity = prepare_transport_identity(scope)
        state = scope.get("state", {})
        batch_item = state.get("_tigrbl_rpc_batch_item") if isinstance(state, dict) else None
        if isinstance(batch_item, dict):
            identity.update(batch_item)
        temp = ctx.get("temp")
        if isinstance(temp, dict) and identity:
            temp["identity"] = identity
    selected = executor or services.default_executor
    impl = services.executors.get(selected)
    if impl is None:
        raise KeyError(f"Unknown executor: {selected}")
    skip_channel_prelude = bool(
        impl.should_skip_channel_prelude(
            runtime=services,
            env=env,
            ctx=ctx,
            plan=plan,
            packed_plan=packed_plan,
        )
    )
    with observe_http_completion(env) as http_completion:
        try:
            if not skip_channel_prelude:
                await services.prepare_channel_context(env, ctx)
            result = await impl.invoke(
                runtime=services,
                env=env,
                ctx=ctx,
                plan=plan,
                packed_plan=packed_plan,
            )
        finally:
            if http_completion is not None:
                await services.complete_channel(env, ctx, http_completion=http_completion)
    if http_completion is None and not skip_channel_prelude:
        await services.complete_channel(env, ctx)
    return result
