from __future__ import annotations

from typing import Any

from ... import events as _ev
from ...stages import Bound, Planned
from ...types import Atom, Ctx, PlannedCtx

ANCHOR = _ev.DISPATCH_OP_RESOLVE


def _dispatch_dict(ctx: Any) -> dict[str, object]:
    temp = getattr(ctx, "temp", None)
    if not isinstance(temp, dict):
        temp = {}
        setattr(ctx, "temp", temp)
    obj = temp.setdefault("dispatch", {})
    if isinstance(obj, dict):
        return obj
    temp["dispatch"] = {}
    return temp["dispatch"]


def _default_status(op_alias: str, target: str | None = None) -> int:
    verb = (target or op_alias).lower()
    return 201 if verb in {"create", "bulk_create"} else 200


def _lookup_op_index(plan: object, protocol: str, selector: str) -> int | None:
    opkey_to_meta = getattr(plan, "opkey_to_meta", {})
    if not isinstance(opkey_to_meta, dict):
        return None

    maybe = opkey_to_meta.get((protocol, selector))
    if isinstance(maybe, int) and maybe >= 0:
        return maybe

    lookup = getattr(plan, "binding_index", None)
    if callable(lookup):
        index = lookup(protocol, selector)
        return index if isinstance(index, int) and index >= 0 else None

    for key, value in opkey_to_meta.items():
        if (
            getattr(key, "proto", None) == protocol
            and getattr(key, "selector", None) == selector
            and isinstance(value, int)
            and value >= 0
        ):
            return value
    return None


def _run(obj: object | None, ctx: Any) -> None:
    del obj
    dispatch = _dispatch_dict(ctx)
    temp = getattr(ctx, "temp", None)
    route = temp.setdefault("route", {}) if isinstance(temp, dict) else {}
    plan = getattr(ctx, "kernel_plan", None) or getattr(ctx, "plan", None)
    if plan is None:
        return

    selector = dispatch.get("binding_selector")
    protocol = dispatch.get("binding_protocol")
    op_index: int | None = None
    if isinstance(protocol, str) and isinstance(selector, str):
        op_index = _lookup_op_index(plan, protocol, selector)

    if op_index is None:
        return

    opmeta = getattr(plan, "opmeta", ())
    if not isinstance(opmeta, (list, tuple)) or op_index >= len(opmeta):
        return
    meta = opmeta[op_index]

    dispatch["opmeta_index"] = op_index
    dispatch["binding"] = op_index
    if isinstance(route, dict):
        route["opmeta_index"] = op_index
        route["binding"] = op_index
    setattr(ctx, "binding", op_index)
    setattr(ctx, "opmeta_index", op_index)
    setattr(ctx, "model", getattr(meta, "model", None))
    alias = getattr(meta, "alias", None)
    setattr(ctx, "op", alias)
    setattr(ctx, "target", getattr(meta, "target", None))
    target = getattr(meta, "target", None)
    if isinstance(alias, str):
        status = None
        if isinstance(route, dict):
            route_status = route.get("status_code")
            if isinstance(route_status, int):
                status = route_status
        if status is None:
            status = _default_status(alias, target if isinstance(target, str) else None)
        if isinstance(route, dict):
            route["status_code"] = status
        setattr(ctx, "status_code", status)


class AtomImpl(Atom[Bound, Planned, Exception]):
    name = "dispatch.op_resolve"
    anchor = ANCHOR

    async def __call__(self, obj: object | None, ctx: Ctx[Bound]) -> Ctx[Planned]:
        _run(obj, ctx)
        return ctx.promote(PlannedCtx)


INSTANCE = AtomImpl()

__all__ = ["ANCHOR", "INSTANCE"]
