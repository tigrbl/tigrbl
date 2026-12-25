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


def bind():
    """One successful selection for this compiled step. Hooks may reroute."""
    last = None

    def resolve(ctx):
        nonlocal last
        temp = ctx.temp
        dispatch = temp.get("dispatch")
        route = temp.get("route")
        plan = getattr(ctx, "kernel_plan", None) or getattr(ctx, "plan", None)
        if (
            not isinstance(dispatch, dict)
            or not isinstance(route, dict)
            or plan is None
        ):
            return _run(None, ctx)
        protocol = dispatch.get("binding_protocol")
        selector = dispatch.get("binding_selector")
        if type(protocol) is not str or type(selector) is not str:
            return _run(None, ctx)
        if (
            last is not None
            and last[0] is plan
            and last[1] == protocol
            and last[2] == selector
        ):
            index = last[3]
        else:
            index = _lookup_op_index(plan, protocol, selector)
            if index is None and protocol != "webtransport.jsonrpc":
                return
            last = plan, protocol, selector, index
        if index is None:
            # Cache only the plan lookup miss, never the selected session.
            index = _selected_index(temp, protocol, selector)
            if index is None:
                return
        _publish(ctx, plan, dispatch, route, index)

    return resolve


def _selected_index(temp, protocol, selector):
    if protocol == "webtransport.jsonrpc":
        selected = temp.get("webtransport_selection")
        if selected is not None and getattr(selected, "selector", None) == selector:
            index = selected.program_id
            if index >= 0 and index == temp.get("program_id"):
                return index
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

    if op_index is None and isinstance(temp, dict):
        op_index = _selected_index(temp, protocol, selector)
    if op_index is None:
        return

    _publish(ctx, plan, dispatch, route, op_index)


def publish_selected(ctx, index):
    """Publish an already resolved operation unless an ingress hook rerouted it."""
    temp = ctx.temp
    hot = temp["hot_ctx"]
    dispatch = temp.setdefault("dispatch", {})
    route = temp.setdefault("route", {})
    if (
        index != temp.get("program_id")
        or hot.program_id != index
        or dispatch.get("binding_protocol") != hot.dispatch_binding_protocol
        or dispatch.get("binding_selector") != hot.dispatch_binding_selector
    ):
        return _run(None, ctx)
    _publish(ctx, ctx.kernel_plan, dispatch, route, index)


def _publish(ctx, plan, dispatch, route, op_index):
    opmeta = getattr(plan, "opmeta", ())
    if not isinstance(opmeta, (list, tuple)) or op_index >= len(opmeta):
        return
    meta = opmeta[op_index]

    dispatch["opmeta_index"] = op_index
    dispatch["binding"] = op_index
    if isinstance(route, dict):
        route["opmeta_index"] = op_index
        route["binding"] = op_index
    alias = getattr(meta, "alias", None)
    target = getattr(meta, "target", None)
    model = getattr(meta, "model", None)
    # Native contexts store these extension attributes directly in their bag.
    bag = ctx.bag if getattr(type(ctx), "_extension_fields_in_bag", False) else None
    if bag is not None:
        bag["binding"] = op_index
        bag["opmeta_index"] = op_index
        bag["model"] = model
        bag["op"] = alias
        bag["target"] = target
    else:
        ctx.binding = op_index
        ctx.opmeta_index = op_index
        ctx.model = model
        ctx.op = alias
        ctx.target = target
    if isinstance(alias, str):
        status = route.get("status_code") if isinstance(route, dict) else None
        if not isinstance(status, int):
            status = _default_status(alias, target if isinstance(target, str) else None)
        if isinstance(route, dict):
            route["status_code"] = status
        if bag is None:
            ctx.status_code = status
        else:
            bag["status_code"] = status


class AtomImpl(Atom[Bound, Planned, Exception]):
    name = "dispatch.op_resolve"
    anchor = ANCHOR

    async def __call__(self, obj: object | None, ctx: Ctx[Bound]) -> Ctx[Planned]:
        _run(obj, ctx)
        return ctx.promote(PlannedCtx)


INSTANCE = AtomImpl()

__all__ = ["ANCHOR", "INSTANCE"]
