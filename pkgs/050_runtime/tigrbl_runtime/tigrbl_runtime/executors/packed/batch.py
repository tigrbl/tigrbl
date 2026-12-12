from __future__ import annotations


from tigrbl_atoms.atoms.ingress import jsonrpc_batch

from ._shared import (
    Any,
    KernelPlan,
    Mapping,
    PackedKernel,
    fields,
    is_dataclass,
)



class _PackedBatchMixin:
    @classmethod
    def _resolve_transport_senders(cls):
        from tigrbl_runtime.channel import channel_senders

        return channel_senders()

    def should_skip_channel_prelude(
        self,
        *,
        runtime: Any,
        env: Any,
        ctx: Any,
        plan: Any,
        packed_plan: Any | None = None,
    ) -> bool:
        del runtime
        if not isinstance(plan, KernelPlan) or not isinstance(packed_plan, PackedKernel):
            return False
        scope = getattr(env, "scope", {}) or {}
        from tigrbl_atoms.atoms.ingress.scope_dispatch import exact_session_program
        program_id = exact_session_program(
            scope, lambda protocol, path: self.select_exact_session(
                plan, packed_plan, protocol, path
            )
        )
        if program_id < 0:
            return False
        hot_op_plan = (
            packed_plan.hot_op_plans[program_id]
            if program_id < len(getattr(packed_plan, "hot_op_plans", ()))
            else None
        )
        if not callable(getattr(hot_op_plan, "direct_session_runner", None)):
            return False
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
        self._seed_batch_policy_from_hot_plan(ctx, hot_op_plan)
        self._seed_batch_scheduler(ctx, hot_op_plan, env)
        return True

    @classmethod
    def _batch_policy_mapping(cls, hot_op_plan: Any | None) -> dict[str, Any]:
        if hot_op_plan is None:
            return {}
        batch = getattr(hot_op_plan, "batch", None)
        if isinstance(batch, Mapping):
            return dict(batch)
        if is_dataclass(batch):
            return {field.name: getattr(batch, field.name) for field in fields(batch)}
        return {}

    @classmethod
    def _seed_batch_policy_from_hot_plan(
        cls, ctx: Any, hot_op_plan: Any | None
    ) -> None:
        batch_policy = cls._batch_policy_mapping(hot_op_plan)
        if not batch_policy:
            return
        try:
            setattr(ctx, "batch_policy", batch_policy)
        except Exception:
            pass
        temp = getattr(ctx, "temp", None)
        if isinstance(temp, dict):
            temp["batch_policy"] = batch_policy
            return
        if isinstance(ctx, Mapping):
            existing = ctx.get("temp")
            if isinstance(existing, dict):
                existing["batch_policy"] = batch_policy
                return
            try:
                ctx["temp"] = {"batch_policy": batch_policy}
            except Exception:
                pass

    @classmethod
    def _seed_batch_scheduler(
        cls, ctx: Any, hot_op_plan: Any | None, env: Any | None = None
    ) -> None:
        batch_policy = cls._batch_policy_mapping(hot_op_plan)
        if not bool(batch_policy.get("enabled", False)):
            return
        try:
            from tigrbl_atoms.atoms.batch.scheduler import ResidentBatchScheduler
        except Exception:
            return

        owner = getattr(env, "app", None) if env is not None else None
        scope = getattr(env, "scope", None) if env is not None else None
        if owner is None and isinstance(scope, Mapping):
            owner = scope.get("app")

        scheduler = None
        if owner is not None:
            scheduler = getattr(owner, "_tigrbl_batch_scheduler", None)
            if not isinstance(scheduler, ResidentBatchScheduler):
                scheduler = ResidentBatchScheduler()
                try:
                    setattr(owner, "_tigrbl_batch_scheduler", scheduler)
                except Exception:
                    pass
        if scheduler is None:
            if not isinstance(cls._resident_batch_scheduler, ResidentBatchScheduler):
                cls._resident_batch_scheduler = ResidentBatchScheduler()
            scheduler = cls._resident_batch_scheduler

        try:
            setattr(ctx, "batch_scheduler", scheduler)
        except Exception:
            pass
        temp = getattr(ctx, "temp", None)
        if isinstance(temp, dict):
            temp["batch_scheduler"] = scheduler
            return
        if isinstance(ctx, Mapping):
            existing = ctx.get("temp")
            if isinstance(existing, dict):
                existing["batch_scheduler"] = scheduler
                return
            try:
                ctx["temp"] = {"batch_scheduler": scheduler}
            except Exception:
                pass

    @classmethod
    def _resolve_error_helpers(cls):
        from tigrbl_typing.status import (
            StatusDetailError,
            create_standardized_error,
        )

        return StatusDetailError, create_standardized_error

    @staticmethod
    def _is_persistence_exception(exc: BaseException) -> bool:
        from tigrbl_typing.status.utils import is_persistence_exception

        return is_persistence_exception(exc)

    _jsonrpc_error_payload = staticmethod(jsonrpc_batch.error_payload)
    _reject_jsonrpc_wrapper_keys = staticmethod(jsonrpc_batch.reject_wrapper_keys)
    _execute_jsonrpc_batch = jsonrpc_batch.execute_batch
