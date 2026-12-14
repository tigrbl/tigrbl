from __future__ import annotations

from tigrbl_typing.gw import GwRawEnvelope
from tigrbl_kernel.ingress import resolve_ingress
from tigrbl_kernel.packed_access import BoundOperation
from tigrbl_atoms.atoms.ingress.binding_inputs import validate_operation
from tigrbl_atoms.atoms.transport.asgi import responses

from tigrbl_kernel.trace import (
    AtomTrace,
    OperationTrace,
    operation_trace_scope,
    record_execution,
    transaction_history,
)

from ._shared import (
    Any,
    KernelPlan,
    Mapping,
    PackedKernel,
    SimpleNamespace,
    _Ctx,
    inspect,
)


class _PackedExecuteMixin:
    async def _execute_packed(
        self,
        env: Any,
        ctx: _Ctx,
        plan: KernelPlan,
        packed: PackedKernel,
        execution: OperationTrace | None = None,
    ) -> None:
        temp = getattr(ctx, "temp", None)
        if not isinstance(temp, dict):
            ctx.temp = {}
            temp = ctx.temp

        hot = self._ensure_hot_ctx(ctx, env)
        if hot.channel_factory is not None:
            temp._views = {"channel": hot.channel_factory}
            hot.channel_factory = None
        ctx.plan = plan
        ctx.kernel_plan = plan
        if hot.method and getattr(ctx, "method", None) in (None, ""):
            ctx.method = hot.method
        if hot.path and getattr(ctx, "path", None) in (None, ""):
            ctx.path = hot.path
        program_id = await resolve_ingress(self, ctx, env, plan, packed, hot)
        if program_id is None:
            return
        bound = temp.get("_bound_operation")

        if (
            execution is not None
            or not isinstance(bound, BoundOperation)
            or bound.packed is not packed
            or bound.index != program_id
        ):
            bound = None
        await self._execute_selected(
            env, ctx, plan, packed, execution, hot, program_id, bound
        )

    async def _execute_selected(
        self, env, ctx, plan, packed, execution, hot, program_id, bound
    ):
        """One operation boundary for preselected and freshly routed requests."""
        StatusDetailError, create_standardized_error = self._resolve_error_helpers()
        temp = ctx.temp
        hot_op_plan = (
            packed.hot_op_plans[program_id]
            if program_id < len(getattr(packed, "hot_op_plans", ()))
            else None
        )
        batch_enabled = self._prepare_batch(ctx, hot_op_plan, env)
        direct_session = callable(getattr(hot_op_plan, "direct_session_runner", None))
        direct = (
            getattr(hot_op_plan, "direct_operation", None)
            if execution is None
            and not getattr(getattr(self, "runtime", None), "trace_atoms", False)
            else None
        )

        if program_id >= len(plan.opmeta):
            await responses.unmatched(env)
            return
        if hot_op_plan is not None:
            ctx.model = hot_op_plan.model
            ctx.op = hot_op_plan.alias
            ctx.target = hot_op_plan.target
        else:
            meta = plan.opmeta[program_id]
            ctx.model = getattr(meta, "model", None)
            ctx.op = getattr(meta, "alias", None)
            ctx.target = getattr(meta, "target", None)
        if execution is not None:
            execution.start(ctx.model, ctx.op)
        env_ref = ctx.get("env")
        if env_ref is None or type(env_ref) is GwRawEnvelope:
            ctx["env"] = SimpleNamespace(method=ctx.op)
        elif getattr(env_ref, "method", None) in (None, "", "unknown"):
            try:
                setattr(env_ref, "method", ctx.op)
            except Exception:
                ctx["env"] = SimpleNamespace(method=ctx.op)
        release_db = None
        acquire_db = None
        if (
            not direct_session
            and (
                direct is None or getattr(direct, "__tigrbl_requires_acquire__", False)
            )
            and (
                batch_enabled
                or getattr(hot_op_plan, "requires_db", None) is not False
                or getattr(hot_op_plan, "tx_scope", None) != "none"
                or getattr(hot_op_plan, "db_acquire_hint", None) == "model_get_db"
                or getattr(direct, "__tigrbl_requires_acquire__", False)
            )
            and not temp.get("_long_lived")
            and getattr(ctx, "_raw_db", None) is None
        ):
            try:
                acquire_db = self._resolve_db_acquire(plan, program_id, hot_op_plan)
                ctx.temp["batch_db_acquire"] = acquire_db
                ctx.batch_db_acquire = acquire_db
                acquired = None
                if not batch_enabled:
                    optional = getattr(acquire_db, "_optional_acquire", acquire_db)
                    acquired = optional(ctx)
                if acquired is not None:
                    db, release_db = acquired
                    ctx._raw_db = db
                    if getattr(ctx, "db", None) is None:
                        ctx.db = db
                    ctx.owns_tx = True
                    if getattr(self.runtime, "trace_sink", None) is not None:
                        ctx.temp["_trace_transaction_baseline"] = transaction_history(
                            db
                        )
                        ctx.temp["_trace_flush_baseline"] = transaction_history(
                            db, event_source="flush_events"
                        )
            except Exception:
                release_db = None
        if (
            not direct_session
            and hot_op_plan is not None
            and hot_op_plan.opview is not None
        ):
            ctx.opview = hot_op_plan.opview
        elif not direct_session:
            app = getattr(ctx, "app", None)
            if app is not None and ctx.model is not None and isinstance(ctx.op, str):
                opview_key = (id(plan), program_id)
                opview = self._opview_cache.get(opview_key)
                if opview is None:
                    opview = self.runtime.kernel.get_opview(app, ctx.model, ctx.op)
                    self._opview_cache[opview_key] = opview
                ctx.opview = opview

        try:
            if hot_op_plan is not None:
                error_phase_segments = hot_op_plan.error_segment_ids
            else:
                error_phase_segments = self._resolve_error_segments(
                    packed,
                    program_id,
                )

            try:
                validate_operation(ctx, hot)
                if direct is not None:
                    ctx.phase = "HANDLER"
                    await direct(ctx)
                elif bound is not None:
                    if getattr(self.runtime, "trace_atoms", False):
                        await bound.runner(ctx)
                    else:
                        await bound.execute(ctx, hot)
                else:
                    await self._resolve_program_runner(packed, program_id, hot_op_plan)(
                        ctx
                    )
            except StatusDetailError as exc:
                if temp.get("session_failure") is exc:
                    raise
                detail = (
                    exc.detail
                    if getattr(exc, "detail", None) not in (None, "")
                    else str(exc)
                )
                error_phase = await self._prepare_error_edge(
                    ctx,
                    packed,
                    error_phase_segments,
                    exc,
                )
                fallback_phase = "ON_ERROR"
                await self._run_error_segments(
                    ctx,
                    packed,
                    error_phase_segments,
                    error_phase,
                    fallback_phase,
                )
                if execution is not None:
                    execution.finish("failed")
                status_code = int(getattr(exc, "status_code", 500) or 500)
                await responses.failure(
                    env, ctx, status_code, detail, headers=getattr(exc, "headers", None)
                )
                return
            except Exception as exc:
                if temp.get("session_failure") is exc:
                    raise
                std = create_standardized_error(exc)
                detail = (
                    std.detail
                    if getattr(std, "detail", None) not in (None, "")
                    else str(std)
                )
                error_phase = await self._prepare_error_edge(
                    ctx,
                    packed,
                    error_phase_segments,
                    exc,
                )
                fallback_phase = "ON_ERROR"
                await self._run_error_segments(
                    ctx,
                    packed,
                    error_phase_segments,
                    error_phase,
                    fallback_phase,
                )
                if execution is not None:
                    execution.finish("failed")
                status_code = int(getattr(std, "status_code", 500) or 500)
                persistence_error = self._is_persistence_exception(exc)
                if persistence_error:
                    if status_code >= 500:
                        status_code = 500
                        detail = "Internal error"
                    else:
                        detail = (
                            "Conflict"
                            if status_code == 409
                            else "Persistence constraint failed"
                        )
                await responses.failure(
                    env,
                    ctx,
                    status_code,
                    detail,
                    headers=getattr(std, "headers", None),
                    sanitize_detail=persistence_error,
                )
                return

            if execution is not None:
                execution.finish("ok")
            if direct_session:
                return
            await responses.success(env, ctx, self._serialize_model_row)
        finally:
            if callable(release_db):
                try:
                    cleanup = release_db()
                    if inspect.isawaitable(cleanup):
                        await cleanup
                except Exception:
                    pass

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
        sink = getattr(runtime, "trace_sink", None)
        if sink is None:
            temp = base_ctx.temp
            bound = temp.get("_bound_operation")
            hot = temp.get("hot_ctx")
            if (
                isinstance(bound, BoundOperation)
                and bound.packed is packed_plan
                and plan.packed is packed_plan
                and hot is not None
                and bound.index == hot.program_id
                and bound.index >= 0
                and temp.get("program_id") == bound.index
            ):
                base_ctx.plan = plan
                if base_ctx.bag.get("kernel_plan") is not plan:
                    base_ctx.kernel_plan = plan
                if hot.method and not base_ctx.get("method"):
                    base_ctx.method = hot.method
                if hot.path and not base_ctx.get("path"):
                    base_ctx.path = hot.path
                await self._execute_selected(
                    env, base_ctx, plan, packed_plan, None, hot, bound.index, bound
                )
            else:
                await self._execute_packed(env, base_ctx, plan, packed_plan)
            return base_ctx.get("result")
        scope = getattr(env, "scope", None)
        execution = (
            OperationTrace()
            if sink is not None and isinstance(scope, Mapping)
            else None
        )
        if execution is not None and getattr(runtime, "trace_atoms", False):
            execution.atoms = AtomTrace()
        try:
            with operation_trace_scope(execution):
                await self._execute_packed(env, base_ctx, plan, packed_plan, execution)
        finally:
            if execution is not None:
                execution.finish("failed")
                record_execution(
                    sink,
                    scope,
                    base_ctx,
                    owned_session=getattr(base_ctx, "_raw_db", None),
                    execution=execution,
                )
        return base_ctx.get("result")
