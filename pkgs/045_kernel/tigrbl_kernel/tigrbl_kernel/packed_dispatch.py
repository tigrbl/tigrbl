"""Kernel ownership of ASGI selection, resource lifetime and response delivery."""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from tigrbl_atoms.atoms.ingress.binding_inputs import validate_operation
from tigrbl_atoms.atoms.ingress.envelopes import TEMP_ENVELOPE_KEYS
from tigrbl_atoms.atoms.ingress.scope_dispatch import (
    project_scope,
    direct_program,
    prepare_exact_scope,
)
from tigrbl_atoms.atoms.transport.asgi import responses
from tigrbl_typing.gw import GwRawEnvelope

from .ingress import resolve_ingress, publish_invocation_identity
from tigrbl_atoms.atoms.ingress import route
from .models import KernelPlan, PackedKernel
from .packed_access import BoundOperation
from .trace import (
    AtomTrace,
    OperationTrace,
    operation_trace_scope,
    record_execution,
    transaction_history,
)


def select_packed_ingress(services, runtime, env, ctx, plan, packed_plan, hot_type):
    """Select a prebound scope only when the configured observers permit it."""
    if not isinstance(plan, KernelPlan) or not isinstance(packed_plan, PackedKernel):
        return False
    if (
        type(ctx) is dict
        and getattr(env, "scope", None)
        and not getattr(runtime, "trace_atoms", False)
        and getattr(runtime, "trace_sink", None) is None
        and prepare_exact_scope(services, env, ctx, plan, packed_plan, hot_type)
    ):
        return True
    selected = direct_program(
        getattr(env, "scope", None) or {}, plan, packed_plan, services.selectors
    )
    if selected is None:
        return False
    program_id, _ = selected
    if isinstance(ctx, Mapping):
        temp = ctx.get("temp")
        if not isinstance(temp, dict):
            temp = {}
            try:
                ctx["temp"] = temp
            except Exception:
                temp = None
        if isinstance(temp, dict):
            temp["program_id"] = program_id
    # Seed only when the selected program enters packed execution.
    return True


async def execute_packed(
    services,
    env: Any,
    ctx: Any,
    plan: KernelPlan,
    packed: PackedKernel,
    execution: OperationTrace | None = None,
) -> None:
    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        ctx.temp = {}
        temp = ctx.temp

    hot = services._ensure_hot_ctx(ctx, env)
    if hot.channel_factory is not None:
        temp._views = {"channel": hot.channel_factory}
        hot.channel_factory = None
    ctx.plan = plan
    ctx.kernel_plan = plan
    if hot.method and getattr(ctx, "method", None) in (None, ""):
        ctx.method = hot.method
    if hot.path and getattr(ctx, "path", None) in (None, ""):
        ctx.path = hot.path
    if execution is not None and execution.atoms is not None:
        label = (
            "dispatch.selected"
            if hot.scope_type == "webtransport"
            else "transport.receive_decode_bind"
        )
        with execution.atoms.measure(label, "INGRESS_PARSE"):
            program_id = await resolve_ingress(services, ctx, env, plan, packed, hot)
    else:
        program_id = await resolve_ingress(services, ctx, env, plan, packed, hot)
    if program_id is None:
        return
    bound = dict.get(temp, "_bound_operation")

    if (
        execution is not None
        or not isinstance(bound, BoundOperation)
        or bound.packed is not packed
        or bound.index != program_id
    ):
        bound = None
    await services._execute_selected(
        env, ctx, plan, packed, execution, hot, program_id, bound
    )


async def _send_failure(execution, *args, **kwargs):
    if execution is None or execution.atoms is None:
        return await responses.failure(*args, **kwargs)
    with execution.atoms.measure("transport.error_send", "EGRESS_FINALIZE"):
        return await responses.failure(*args, **kwargs)


async def execute_selected(
    services, env, ctx, plan, packed, execution, hot, program_id, bound
):
    """One operation boundary for preselected and freshly routed requests."""
    StatusDetailError, create_standardized_error = services._resolve_error_helpers()
    temp = ctx.temp
    binding = services.selectors.program(packed, program_id)
    hot_op_plan = binding.operation
    batch_enabled = services._prepare_batch(ctx, hot_op_plan, env)
    direct_session = binding.session
    tracing = execution is not None or getattr(services.runtime, "trace_atoms", False)
    direct = None if tracing else binding.direct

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
        and (binding.direct_db if direct is not None else batch_enabled or binding.needs_db)
        and (not dict.get(temp, "_long_lived") or hot_op_plan.transfer is not None)
        and getattr(ctx, "_raw_db", None) is None
    ):
        try:
            acquire_db = services._resolve_db_acquire(plan, program_id, hot_op_plan)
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
                if getattr(services.runtime, "trace_sink", None) is not None:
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
            opview = services._opview_cache.get(opview_key)
            if opview is None:
                opview = services.runtime.kernel.get_opview(app, ctx.model, ctx.op)
                services._opview_cache[opview_key] = opview
            ctx.opview = opview

    try:
        if hot_op_plan is not None:
            error_phase_segments = hot_op_plan.error_segment_ids
        else:
            error_phase_segments = services._resolve_error_segments(
                packed,
                program_id,
            )

        try:
            validate_operation(ctx, hot)
            if direct is not None:
                ctx.phase = "HANDLER"
                await direct(ctx)
            elif bound is not None:
                if getattr(services.runtime, "trace_atoms", False):
                    await bound.runner(ctx)
                else:
                    await bound.execute(ctx, hot)
            else:
                runner = binding.runner
                if runner is None or tracing:
                    runner = services._resolve_program_runner(packed, program_id, hot_op_plan)
                    if not tracing:
                        binding.runner = runner
                await runner(ctx)
        except StatusDetailError as exc:
            if temp.get("session_failure") is exc:
                raise
            detail = (
                exc.detail
                if getattr(exc, "detail", None) not in (None, "")
                else str(exc)
            )
            error_phase = await services._prepare_error_edge(
                ctx,
                packed,
                error_phase_segments,
                exc,
            )
            fallback_phase = "ON_ERROR"
            await services._run_error_segments(
                ctx,
                packed,
                error_phase_segments,
                error_phase,
                fallback_phase,
            )
            if execution is not None:
                execution.finish("failed")
            status_code = int(getattr(exc, "status_code", 500) or 500)
            await _send_failure(
                execution,
                env,
                ctx,
                status_code,
                detail,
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
            error_phase = await services._prepare_error_edge(
                ctx,
                packed,
                error_phase_segments,
                exc,
            )
            fallback_phase = "ON_ERROR"
            await services._run_error_segments(
                ctx,
                packed,
                error_phase_segments,
                error_phase,
                fallback_phase,
            )
            if execution is not None:
                execution.finish("failed")
            status_code = int(getattr(std, "status_code", 500) or 500)
            persistence_error = services._is_persistence_exception(exc)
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
            await _send_failure(
                execution,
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
        if (
            execution is not None
            and execution.atoms is not None
            and hot.scope_type == "webtransport"
        ):
            with execution.atoms.measure("transport.encode_send", "EGRESS_FINALIZE"):
                await responses.success(env, ctx, services._serialize_model_row)
        else:
            await responses.success(env, ctx, services._serialize_model_row)
    finally:
        if callable(release_db):
            try:
                cleanup = release_db()
                if inspect.isawaitable(cleanup):
                    await cleanup
            except Exception:
                pass


async def dispatch(
    services, runtime, env, base_ctx, plan, packed_plan, *, fresh_http=None
):
    sink = getattr(runtime, "trace_sink", None)
    if sink is None:
        temp = base_ctx.temp
        # The projected native channel carries no user selection or overrides.
        # Frame mounts must run their protocol-specific prelude before selection.
        if fresh_http is not None and not getattr(runtime, "trace_atoms", False):
            hot = fresh_http
            if (hot.method, hot.path) in packed_plan.rest_exact_route_to_program and (
                hot.method != "POST"
                or not route.resolve_frame_endpoint(services, base_ctx, hot)
            ):
                index = route.prime_exact_route_program(
                    services, base_ctx, env, packed_plan, hot
                )
                if index >= 0:
                    base_ctx.plan = plan
                    base_ctx.kernel_plan = plan
                    publish_invocation_identity(temp, hot, base_ctx)
                    await services._execute_selected(
                        env, base_ctx, plan, packed_plan, None, hot, index, None
                    )
                    return base_ctx.get("result")
        bound = dict.get(temp, "_bound_operation")
        hot = dict.get(temp, "hot_ctx")
        if (
            isinstance(bound, BoundOperation)
            and bound.packed is packed_plan
            and plan.packed is packed_plan
            and hot is not None
            and bound.index == hot.program_id
            and bound.index >= 0
            and dict.get(temp, "program_id") == bound.index
        ):
            base_ctx.plan = plan
            if base_ctx.bag.get("kernel_plan") is not plan:
                base_ctx.kernel_plan = plan
            if hot.method and not base_ctx.get("method"):
                base_ctx.method = hot.method
            if hot.path and not base_ctx.get("path"):
                base_ctx.path = hot.path
            await services._execute_selected(
                env, base_ctx, plan, packed_plan, None, hot, bound.index, bound
            )
        else:
            await services._execute_packed(env, base_ctx, plan, packed_plan)
        return base_ctx.get("result")
    scope = getattr(env, "scope", None)
    execution = (
        OperationTrace() if sink is not None and isinstance(scope, Mapping) else None
    )
    if execution is not None and getattr(runtime, "trace_atoms", False):
        execution.atoms = base_ctx.temp.pop("_record_atoms", None) or AtomTrace()
    try:
        with operation_trace_scope(execution):
            await services._execute_packed(env, base_ctx, plan, packed_plan, execution)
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


def bind_scope(services, env, hot_type):
    """Project stable scope fields once and allocate isolated invocation slots."""
    fields = project_scope(env, dict)
    params = fields["path_params"]

    def create(temp):
        hot = hot_type(**fields)
        if params is not None:
            hot.path_params = hot.route_path_params = dict(params)
        services._sync_hot_from_temp(temp, hot)
        return hot

    def projected(temp):
        # The caller will assign binding and channel selectors. Replay
        # custom projections, including those supplied by ingress hooks.
        route = temp.get("route")
        dispatch = temp.get("dispatch")
        if (
            type(route) is dict
            and type(dispatch) is dict
            and route.keys() <= {"protocol", "selector", "path_params", "endpoint"}
            and dispatch.keys()
            <= {"channel_protocol", "channel_selector", "path_params"}
            and "egress" not in temp
            and TEMP_ENVELOPE_KEYS.isdisjoint(temp)
        ):
            hot = hot_type(**fields)
            if "path_params" in route:
                hot.route_path_params = hot.path_params = services._coerce_dict(
                    route["path_params"]
                )
            elif params is not None:
                hot.route_path_params = hot.path_params = dict(params)
            return hot
        return create(temp)

    create.projected = projected
    return create


def ensure_hot_context(services, ctx, env, hot_type):
    temp = object.__getattribute__(ctx, "temp")
    if not isinstance(temp, dict):
        ctx.temp = {}
        temp = ctx.temp
    hot = dict.get(temp, "hot_ctx")
    if isinstance(hot, hot_type):
        return hot

    hot = project_scope(env, hot_type)
    services._sync_hot_from_temp(temp, hot)
    temp["hot_ctx"] = hot
    return hot
