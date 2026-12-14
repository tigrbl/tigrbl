from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from types import SimpleNamespace
from typing import Any

from .phase_runner import _invoke
from .types import _Ctx
from tigrbl_typing.phases import canonicalize_phase_input as normalize_phase


async def _run(
    self,
    model: type,
    alias: str,
    *,
    db: Any,
    request: Any | None = None,
    ctx: Any | None = None,
) -> Any:
    phases = self._build_op(model, alias)
    base_ctx = _Ctx.ensure(request=request, db=db, seed=ctx)
    return await _invoke(request=request, db=db, phases=phases, ctx=base_ctx)


async def _run_phase_chain(self, ctx: _Ctx, phases: Any) -> None:
    for _phase, steps in (phases or {}).items():
        ctx.phase = normalize_phase(_phase)
        for step in steps or ():
            rv = step(ctx)
            if hasattr(rv, "__await__"):
                await rv


def resolve_phase_chains(model: type, alias: str) -> Mapping[str, list[Any]]:
    """Resolve executable phase chains for a model operation."""
    from tigrbl_kernel import build_phase_chains

    return build_phase_chains(model, alias) or {}


async def invoke_op(
    *,
    request: Any = None,
    db: Any = None,
    model: type,
    alias: str,
    ctx: MutableMapping[str, Any] | None = None,
    phases: Mapping[str, list[Any]] | None = None,
    defer_response=None,
    linked=None,
    owner=None,
) -> Any:
    """Resolve operation metadata and execute its phase lifecycle."""
    from tigrbl_kernel import _default_kernel, get_cached_specs

    seed_ctx: MutableMapping[str, Any] = dict(ctx or {})
    seed_ctx.setdefault("model", model)
    seed_ctx.setdefault("op", alias)
    seed_ctx.setdefault("method", alias)
    if request is not None:
        seed_ctx.setdefault("request", request)
    if db is not None:
        seed_ctx.setdefault("db", db)
    if seed_ctx.get("env") is None:
        seed_ctx["env"] = SimpleNamespace(method=alias)
    seed_ctx.setdefault("skip_egress", True)

    app_ref = (
        getattr(request, "app", None)
        or seed_ctx.get("app")
        or seed_ctx.get("router")
        or model
    )
    seed_ctx.setdefault("app", app_ref)
    seed_ctx.setdefault("router", seed_ctx.get("router") or app_ref)

    if seed_ctx.get("specs") is None:
        specs = get_cached_specs(model)
        if specs is not None:
            seed_ctx["specs"] = specs

    if seed_ctx.get("opview") is None:
        try:
            seed_ctx["opview"] = _default_kernel.get_opview(app_ref, model, alias)
        except Exception:
            # Some call paths rely only on specs/schemas and can proceed without
            # a compiled opview.
            pass

    if (
        owner is not None
        and phases is None
        and request is None
        and isinstance(seed_ctx.get("payload"), dict)
        and not seed_ctx.get("query_params")
    ):
        from tigrbl_kernel.packed_access import link_direct_operation

        selected = link_direct_operation(owner, model, alias)
        if selected is not None:
            plan, index, linked = selected
            phases = plan.phase_chains[index]
            seed_ctx["kernel_plan"] = plan
    if linked is not None:
        # A nested call cannot reuse the caller's slots or envelope projection.
        temp = dict(seed_ctx.get("temp") or {})
        temp.pop("hot_ctx", None)
        seed_ctx["temp"] = temp
    if phases is None:
        phases = resolve_phase_chains(model, alias)
    else:
        # A resolved continuation already consumed its input at the boundary.
        seed_ctx["skip_ingress"] = True
        seed_ctx["skip_egress"] = True
    if not phases:
        raise LookupError(f"No compiled operation for {model.__name__}.{alias}")
    return await _invoke(
        request=request,
        db=db,
        phases=phases,
        ctx=seed_ctx,
        _owned_seed=True,
        defer_response=defer_response,
        linked=linked,
    )
