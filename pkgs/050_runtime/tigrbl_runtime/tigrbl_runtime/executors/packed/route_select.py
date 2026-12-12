from __future__ import annotations

from tigrbl_atoms.atoms.ingress import route

from ._shared import (
    Any,
    HotCtx,
    KernelPlan,
    Mapping,
    PackedKernel,
    _Ctx,
    _TRANSPORT_KIND_CHANNEL,
    _TRANSPORT_KIND_JSONRPC,
    _TRANSPORT_KIND_REST,
    _kernel_resolve_program_id_from_exact_websocket,
    _kernel_normalize_jsonrpc_mount_path,
    _kernel_resolve_hot_exact_jsonrpc_routes,
    _kernel_resolve_program_id_from_exact_route,
    _kernel_resolve_webtransport_program,
)


class _PackedRouteSelectMixin:
    select_stream_program = staticmethod(_kernel_resolve_webtransport_program)
    kind_rest = _TRANSPORT_KIND_REST
    kind_jsonrpc = _TRANSPORT_KIND_JSONRPC
    kind_channel = _TRANSPORT_KIND_CHANNEL


    def select_exact_session(
        self,
        plan: KernelPlan,
        packed: PackedKernel,
        protocol: str,
        path: str,
    ) -> int:
        return _kernel_resolve_program_id_from_exact_websocket(
            plan,
            packed,
            protocol,
            path,
            self._hot_exact_websocket_route_cache,
        )

    def _prime_webtransport_program(
        self,
        ctx: _Ctx,
        env: Any,
        plan: KernelPlan,
        packed: PackedKernel,
    ) -> int:
        return route.prime_webtransport_program(self, ctx, env, plan, packed)

    def _prime_exact_channel_program(
        self,
        ctx: _Ctx,
        env: Any,
        plan: KernelPlan,
        packed: PackedKernel,
    ) -> int:
        return route.prime_exact_channel_program(self, ctx, env, plan, packed)

    def _prime_exact_websocket_program(
        self,
        ctx: _Ctx,
        env: Any,
        plan: KernelPlan,
        packed: PackedKernel,
    ) -> int:
        return self._prime_exact_channel_program(ctx, env, plan, packed)

    def _resolve_program_id_from_exact_route(
        self, packed: PackedKernel, method: str, path: str
    ) -> int:
        return _kernel_resolve_program_id_from_exact_route(
            packed,
            method,
            path,
            self._hot_exact_route_cache,
            self._hot_exact_route_verify_cache,
        )

    def _resolve_hot_exact_jsonrpc_routes(
        self, plan: KernelPlan
    ) -> Mapping[str, Mapping[str, tuple[int, str, str]]]:
        return _kernel_resolve_hot_exact_jsonrpc_routes(
            plan,
            self._hot_exact_jsonrpc_cache,
        )

    @staticmethod
    def _normalize_jsonrpc_mount_path(path: str) -> str:
        return _kernel_normalize_jsonrpc_mount_path(path)

    def _resolve_jsonrpc_endpoint_for_path(self, ctx: _Ctx, hot: HotCtx) -> str | None:
        return route.resolve_jsonrpc_endpoint_for_path(self, ctx, hot)

    async def _prime_exact_jsonrpc_program(
        self,
        ctx: _Ctx,
        env: Any,
        plan: KernelPlan,
        packed: PackedKernel,
    ) -> int:
        return await route.prime_exact_jsonrpc_program(self, ctx, env, plan, packed)

    def _prime_exact_route_program(
        self, ctx: _Ctx, env: Any, packed: PackedKernel
    ) -> int:
        return route.prime_exact_route_program(self, ctx, env, packed)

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
