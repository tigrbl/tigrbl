from __future__ import annotations
from typing import Any
from tigrbl_atoms.atoms.session.webtransport_session_plan import (
    WebTransportSessionPlan as WebTransportSessionPlan,
)
from tigrbl_typing.gw.raw import GwRawEnvelope
from tigrbl_atoms.atoms.ingress.asgi import (
    AsgiLifecycle as AsgiLifecycle,
    AsgiIngressPlan as AsgiIngressPlan,
    AsgiOperationMiss as AsgiOperationMiss,
    select_asgi_ingress,
    select_asgi_operation_miss as select_asgi_operation_miss,
    dispatch_scope,
    invoke_with_channel,
)


class KernelAsgiApp:
    """A kernel entry point configured for one application."""

    def __init__(self, app: Any, services: Any) -> None:
        self.app = app
        self.services = services

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await dispatch_scope(
            self.app,
            scope,
            receive,
            send,
            select=select_asgi_ingress,
            invoke=self.invoke,
        )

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
            self.services,
            env=env,
            ctx=ctx,
            plan=plan,
            packed_plan=packed_plan,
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
    selected = executor or services.default_executor
    impl = services.executors.get(selected)
    if impl is None:
        raise KeyError(f"Unknown executor: {selected}")
    return await invoke_with_channel(
        impl, services, env=env, ctx=ctx, plan=plan, packed_plan=packed_plan
    )
