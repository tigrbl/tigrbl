from __future__ import annotations

from ._shared import Any, HotCtx, Mapping, PackedKernel, _Ctx


class _PackedRouteSelectMixin:
    @classmethod
    def _prepare_compiled_context(
        cls,
        ctx: _Ctx,
        packed: PackedKernel,
        program_id: int,
        hot_op_plan: Any | None,
    ) -> HotCtx | None:
        temp = getattr(ctx, "temp", None)
        if not isinstance(temp, dict):
            return None
        hot = dict.get(temp, "hot_ctx")
        if not isinstance(hot, HotCtx):
            return None
        hot.program_id = program_id
        hot.route_program_id = program_id
        hot.route_opmeta_index = program_id
        if not hot.route_protocol:
            hot.route_protocol = hot.protocol
        if not hot.route_selector:
            hot.route_selector = hot.selector
        if not hot.dispatch_binding_protocol:
            hot.dispatch_binding_protocol = hot.route_protocol or hot.protocol
        if not hot.dispatch_binding_selector:
            hot.dispatch_binding_selector = hot.route_selector or hot.selector
        if hot.dispatch_channel_protocol or hot.dispatch_channel_selector:
            if not hot.dispatch_channel_protocol:
                hot.dispatch_channel_protocol = hot.route_protocol or hot.protocol
            if not hot.dispatch_channel_selector:
                hot.dispatch_channel_selector = hot.route_selector or hot.selector
        hot.transport_kind_id = cls._resolve_program_transport_kind_id(
            packed, program_id, hot_op_plan
        )
        if hot.method and getattr(ctx, "method", None) in (None, ""):
            ctx.method = hot.method
        if hot.path and getattr(ctx, "path", None) in (None, ""):
            ctx.path = hot.path
        proto_to_id = getattr(packed, "proto_to_id", None)
        if hot.proto_id < 0 and isinstance(proto_to_id, Mapping):
            proto_id = cls._coerce_int(proto_to_id.get(hot.protocol))
            if proto_id is not None:
                hot.proto_id = proto_id
        selector_to_id = getattr(packed, "selector_to_id", None)
        if hot.selector_id < 0 and isinstance(selector_to_id, Mapping):
            selector_id = cls._coerce_int(selector_to_id.get(hot.selector))
            if selector_id is not None:
                hot.selector_id = selector_id
        return hot
