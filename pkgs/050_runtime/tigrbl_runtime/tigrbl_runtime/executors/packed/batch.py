from __future__ import annotations


from functools import lru_cache

from tigrbl_kernel.models import BatchOpPlan
from tigrbl_atoms.atoms.ingress.scope_dispatch import direct_program, prepare_exact_scope
from ..ctx.hot import HotCtx
from ._shared import (
    Any,
    KernelPlan,
    Mapping,
    PackedKernel,
    fields,
    is_dataclass,
)


@lru_cache(maxsize=128)
def _batch_template(batch: BatchOpPlan) -> dict[str, Any]:
    return {field.name: getattr(batch, field.name) for field in fields(batch)}


class _PackedBatchMixin:
    def should_skip_channel_prelude(
        self,
        *,
        runtime: Any,
        env: Any,
        ctx: Any,
        plan: Any,
        packed_plan: Any | None = None,
    ) -> bool:
        if not isinstance(plan, KernelPlan) or not isinstance(
            packed_plan, PackedKernel
        ):
            return False
        if (
            type(ctx) is dict
            and getattr(env, "scope", None)
            and not getattr(runtime, "trace_atoms", False)
            and getattr(runtime, "trace_sink", None) is None
            and prepare_exact_scope(self, env, ctx, plan, packed_plan, HotCtx)
        ):
            return True
        selected = direct_program(
            getattr(env, "scope", None) or {}, plan, packed_plan, self.selectors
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

    def _prepare_batch(self, ctx: Any, hot_op_plan: Any, env: Any) -> bool:
        policy = self._batch_policy_mapping(hot_op_plan)
        if not policy:
            return False
        self._seed_batch_policy_from_hot_plan(ctx, hot_op_plan, batch_policy=policy)
        if not policy.get("enabled"):
            return False
        self._seed_batch_scheduler(ctx, hot_op_plan, env, batch_policy=policy)
        return True

    @classmethod
    def _batch_policy_mapping(cls, hot_op_plan: Any | None) -> dict[str, Any]:
        if hot_op_plan is None:
            return {}
        batch = getattr(hot_op_plan, "batch", None)
        if type(batch) is BatchOpPlan:
            # Hooks can mutate the per-invocation policy even with batching off.
            return _batch_template(batch).copy()
        if isinstance(batch, Mapping):
            return dict(batch)
        if is_dataclass(batch):
            return {field.name: getattr(batch, field.name) for field in fields(batch)}
        return {}

    @classmethod
    def _seed_batch_policy_from_hot_plan(
        cls,
        ctx: Any,
        hot_op_plan: Any | None,
        *,
        batch_policy: dict[str, Any] | None = None,
    ) -> None:
        if batch_policy is None:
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
        cls,
        ctx: Any,
        hot_op_plan: Any | None,
        env: Any | None = None,
        *,
        batch_policy: dict[str, Any] | None = None,
    ) -> None:
        if batch_policy is None:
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
