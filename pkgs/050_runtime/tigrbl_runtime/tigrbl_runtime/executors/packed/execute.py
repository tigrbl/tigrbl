from __future__ import annotations

from tigrbl_atoms.atoms.ingress.program import resolve_ingress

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
    _TRANSPORT_KIND_JSONRPC,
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
        _send_json, _send_transport_response = self._resolve_transport_senders()
        StatusDetailError, create_standardized_error = self._resolve_error_helpers()

        temp = getattr(ctx, "temp", None)
        if not isinstance(temp, dict):
            ctx.temp = {}
            temp = ctx.temp

        hot = self._ensure_hot_ctx(ctx, env)
        ctx.plan = plan
        ctx.kernel_plan = plan
        if hot.method and getattr(ctx, "method", None) in (None, ""):
            ctx.method = hot.method
        if hot.path and getattr(ctx, "path", None) in (None, ""):
            ctx.path = hot.path
        program_id = await resolve_ingress(self, ctx, env, plan, packed, hot)
        if program_id is None:
            return

        hot_op_plan = (
            packed.hot_op_plans[program_id]
            if program_id < len(getattr(packed, "hot_op_plans", ()))
            else None
        )
        self._seed_batch_policy_from_hot_plan(ctx, hot_op_plan)
        self._seed_batch_scheduler(ctx, hot_op_plan, env)
        direct_session = callable(getattr(hot_op_plan, "direct_session_runner", None))

        if program_id >= len(plan.opmeta):
            await _send_json(
                env, 404, {"detail": "No runtime operation matched request."}
            )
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
        if env_ref is None:
            ctx["env"] = SimpleNamespace(method=ctx.op)
        elif getattr(env_ref, "method", None) in (None, "", "unknown"):
            try:
                setattr(env_ref, "method", ctx.op)
            except Exception:
                ctx["env"] = SimpleNamespace(method=ctx.op)
        release_db = None
        acquire_db = None
        batch_policy = self._batch_policy_mapping(hot_op_plan)
        batch_enabled = bool(batch_policy.get("enabled", False))
        if (
            not direct_session
            and getattr(ctx, "_raw_db", None) is None
        ):
            try:
                acquire_db = self._resolve_db_acquire(plan, program_id, hot_op_plan)
                ctx.temp["batch_db_acquire"] = acquire_db
                ctx.batch_db_acquire = acquire_db
                if not batch_enabled:
                    db, release_db = acquire_db(ctx)
                    ctx._raw_db = db
                    if getattr(ctx, "db", None) is None:
                        ctx.db = db
                    ctx.owns_tx = True
                    if getattr(self.runtime, "trace_sink", None) is not None:
                        ctx.temp["_trace_transaction_baseline"] = transaction_history(db)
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
                if hot.transport_kind_id == _TRANSPORT_KIND_JSONRPC and isinstance(
                    hot.parsed_json, dict
                ):
                    opview = getattr(ctx, "opview", None)
                    schema_in = getattr(opview, "schema_in", None)
                    field_names = tuple(getattr(schema_in, "fields", ()) or ())
                    if field_names:
                        self._reject_jsonrpc_wrapper_keys(
                            hot.parsed_json.get("params", {}),
                            field_names=field_names,
                        )
                await self._resolve_program_runner(
                    packed,
                    program_id,
                    hot_op_plan,
                )(ctx)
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
                payload = self._jsonrpc_error_payload(ctx, status_code, detail)
                await _send_json(
                    env,
                    200 if payload is not None else status_code,
                    payload or {"detail": detail},
                    headers=getattr(exc, "headers", None),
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
                payload = self._jsonrpc_error_payload(
                    ctx,
                    status_code,
                    detail,
                    sanitize_detail=persistence_error,
                )
                await _send_json(
                    env,
                    200 if payload is not None else status_code,
                    payload or {"detail": detail},
                    headers=getattr(std, "headers", None),
                )
                return

            if execution is not None:
                execution.finish("ok")
            if direct_session:
                return
            if isinstance(temp, dict) and temp.get("_tigrbl_hot_direct_create") is True:
                status = int(getattr(ctx, "status_code", 201) or 201)
                payload = self._serialize_model_row(getattr(ctx, "result", None))
                await _send_json(env, status, payload)
                return
            if hot.route_short_circuit and hot.egress_transport_response:
                await _send_transport_response(env, ctx)
                return

            await _send_transport_response(env, ctx)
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

        base_ctx = _Ctx.ensure(
            request=ctx.get("request") if isinstance(ctx, Mapping) else None,
            db=ctx.get("db") if isinstance(ctx, Mapping) else None,
            seed=ctx,
        )
        sink = getattr(runtime, "trace_sink", None)
        scope = getattr(env, "scope", None)
        execution = (
            OperationTrace() if sink is not None and isinstance(scope, Mapping) else None
        )
        if execution is not None and getattr(runtime, "trace_atoms", False):
            execution.atoms = AtomTrace()
        try:
            with operation_trace_scope(execution):
                await self._execute_packed(env, base_ctx, plan, packed_plan, execution)
        finally:
            if execution is not None:
                execution.finish("failed")
                hot = base_ctx.temp.get("hot_ctx")
                record_execution(
                    sink, scope, base_ctx,
                    jsonrpc=getattr(hot, "transport_kind_id", None) == _TRANSPORT_KIND_JSONRPC,
                    owned_session=getattr(base_ctx, "_raw_db", None),
                    execution=execution,
                )
        return base_ctx.get("result")
