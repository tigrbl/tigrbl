from __future__ import annotations

from ._shared import HotCtx, Mapping, PackedKernel, _Ctx


class _PackedRequestSelectMixin:
    def _require_program_id_from_ctx(self, ctx: _Ctx) -> int:
        temp = getattr(ctx, "temp", None)
        if not isinstance(temp, dict):
            ctx.temp = {}
            temp = ctx.temp

        hot = dict.get(temp, "hot_ctx")
        if isinstance(hot, HotCtx):
            value = (
                hot.route_program_id if hot.route_program_id >= 0 else hot.program_id
            )
            if value >= 0:
                temp["program_id"] = value
                return value

        route = dict.get(temp, "route")
        if isinstance(route, dict):
            for key in ("program_id", "opmeta_index"):
                value = self._coerce_int(route.get(key))
                if value is not None:
                    temp["program_id"] = value
                    return value

        value = self._coerce_int(dict.get(temp, "program_id"))
        if value is not None:
            return value

        return -1

    def _resolve_program_id_from_dispatch(self, ctx: _Ctx, packed: PackedKernel) -> int:
        temp = getattr(ctx, "temp", None)
        if not isinstance(temp, dict):
            return -1

        hot = dict.get(temp, "hot_ctx")
        if isinstance(hot, HotCtx) and hot.program_id >= 0:
            temp["program_id"] = hot.program_id
            return hot.program_id

        selector = hot.dispatch_binding_selector if isinstance(hot, HotCtx) else ""
        protocol = hot.dispatch_binding_protocol if isinstance(hot, HotCtx) else ""
        if not selector or not protocol:
            dispatch = dict.get(temp, "dispatch")
            if not isinstance(dispatch, dict):
                return -1
            raw_selector = dispatch.get("binding_selector")
            raw_protocol = dispatch.get("binding_protocol")
            selector = raw_selector if isinstance(raw_selector, str) else ""
            protocol = raw_protocol if isinstance(raw_protocol, str) else ""
        if not selector or not protocol:
            return -1

        selector_to_id = getattr(packed, "selector_to_id", None)
        proto_to_id = getattr(packed, "proto_to_id", None)
        route_to_program = getattr(packed, "route_to_program", None)
        if not (
            isinstance(selector_to_id, Mapping)
            and isinstance(proto_to_id, Mapping)
            and route_to_program is not None
        ):
            return -1

        selector_id = self._coerce_int(selector_to_id.get(selector))
        proto_id = self._coerce_int(proto_to_id.get(protocol))
        if selector_id is None or proto_id is None:
            return -1
        if not (0 <= proto_id < len(route_to_program)):
            return -1

        row = route_to_program[proto_id]
        if not (0 <= selector_id < len(row)):
            return -1

        program_id = self._coerce_int(row[selector_id])
        if program_id is None or program_id < 0:
            return -1

        temp["program_id"] = program_id
        if isinstance(hot, HotCtx):
            hot.proto_id = proto_id
            hot.selector_id = selector_id
            hot.program_id = program_id
            hot.route_program_id = program_id
            hot.route_opmeta_index = program_id
        return program_id
