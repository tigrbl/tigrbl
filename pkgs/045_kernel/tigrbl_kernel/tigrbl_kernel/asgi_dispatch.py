from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from tigrbl_atoms import protocol_scope
from tigrbl_atoms.atoms.transport import asgi
from tigrbl_atoms.atoms.ingress import identity_specs
from tigrbl_atoms.atoms.dispatch.op_resolve import _lookup_op_index
from tigrbl_atoms.atoms.ingress.identity import prepare_transport_identity
from tigrbl_atoms.atoms.transport.completion_fence import (
    HTTP_ACTIONS,
    HttpCompletion,
    observe_http_completion,
    finish_http_completion,
)
from tigrbl_core._spec import AtomLifetime
from tigrbl_core.config.constants import __JSONRPC_DEFAULT_ENDPOINT_MAPPINGS__
from tigrbl_atoms.atoms.transport.asgi_channel import bind_asgi_ingress
from tigrbl_atoms.protocol_scope import AsgiScope, AsgiScopeKind
from tigrbl_typing.gw.raw import GwRawEnvelope

from .webtransport_session_plan import WebTransportSessionPlan


class AsgiLifecycle(str, Enum):
    REQUEST = "request"
    WEBSOCKET_SESSION = "websocket_session"
    WEBTRANSPORT_SESSION = "webtransport_session"
    APPLICATION = "application"


@dataclass(frozen=True, slots=True)
class AsgiIngressPlan:
    lifecycle: AsgiLifecycle
    default_scheme: str | None = None
    request_bound: bool = False


def _compile_ingress(lifecycle, specs, scheme=None):
    available = set()
    request_bound = False
    for spec in specs:
        if not available.issuperset(spec.requires):
            raise ValueError(f"missing identity prerequisites for {spec.name}")
        available.update(spec.provides)
        if spec.lifetime == AtomLifetime.REQUEST:
            request_bound = spec.compilation.bindable
    if request_bound and lifecycle != AsgiLifecycle.REQUEST:
        raise ValueError("request identity requires a request scope")
    return AsgiIngressPlan(lifecycle, scheme, request_bound)


_INGRESS_PLANS = {
    AsgiScopeKind.HTTP: _compile_ingress(AsgiLifecycle.REQUEST, identity_specs.HTTP),
    AsgiScopeKind.WEBSOCKET: _compile_ingress(AsgiLifecycle.WEBSOCKET_SESSION, identity_specs.WEBSOCKET, "ws"),
    AsgiScopeKind.WEBTRANSPORT: _compile_ingress(
        AsgiLifecycle.WEBTRANSPORT_SESSION, identity_specs.WEBTRANSPORT, "webtransport"
    ),
    AsgiScopeKind.LIFESPAN: AsgiIngressPlan(AsgiLifecycle.APPLICATION),
}


def select_asgi_ingress(projection: AsgiScope) -> AsgiIngressPlan:
    """Select the carrier lifecycle before operation dispatch."""
    return _INGRESS_PLANS[projection.kind]


@dataclass(frozen=True, slots=True)
class AsgiOperationMiss:
    status_code: int
    detail: str = ""
    close_event: str | None = None


_OPERATION_MISSES = {
    AsgiScopeKind.WEBSOCKET: AsgiOperationMiss(4404, close_event="websocket.close"),
    AsgiScopeKind.WEBTRANSPORT: AsgiOperationMiss(
        4404, close_event="webtransport.close"
    ),
}
_HTTP_MISS = AsgiOperationMiss(404, "No runtime operation matched request.")
_METHOD_NOT_ALLOWED = AsgiOperationMiss(405, "Method Not Allowed")


def select_asgi_operation_miss(
    scope_kind: str, *, method_not_allowed: bool = False
) -> AsgiOperationMiss:
    if method_not_allowed:
        return _METHOD_NOT_ALLOWED
    return _OPERATION_MISSES.get(scope_kind, _HTTP_MISS)


async def dispatch_scope(
    app, scope, receive, send, *, select, invoke, bind_session=None
):
    """Project the carrier once, then enter the selected lifecycle."""
    state = scope.get("state")
    batch_item = (
        state.get("_tigrbl_rpc_batch_item") if isinstance(state, dict) else None
    )
    plan = (
        scope.get("_tigrbl_asgi_ingress_plan") if isinstance(batch_item, dict) else None
    )
    projection = (
        protocol_scope._cached_scope(scope)
        if isinstance(plan, AsgiIngressPlan)
        else None
    )
    if projection is None:
        projection = protocol_scope.project_asgi_scope(scope)
        plan = None
    if plan is None:
        plan = select(projection)
        scope["_tigrbl_asgi_ingress_plan"] = plan
    if getattr(app, "_migration_startup_pending", False):
        if plan.lifecycle is AsgiLifecycle.REQUEST:
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [(b"content-length", b"0")],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return
        if plan.lifecycle is AsgiLifecycle.WEBSOCKET_SESSION:
            await send({"type": "websocket.close", "code": 1013})
            return
    scope["app"] = app
    if plan.default_scheme and not scope.get("scheme"):
        scope["scheme"] = plan.default_scheme
    send = bind_asgi_ingress(
        scope, projection, send, app.trace_sink, request_bound=plan.request_bound
    )
    if plan.lifecycle is AsgiLifecycle.APPLICATION:
        await app._handle_lifespan(scope, receive, send)
        return
    if plan.lifecycle is AsgiLifecycle.REQUEST and await app._handle_http_prelude(
        scope, receive, send
    ):
        return

    env = GwRawEnvelope(kind="asgi3", scope=scope, receive=receive, send=send)
    if plan.lifecycle is AsgiLifecycle.WEBTRANSPORT_SESSION:
        session = WebTransportSessionPlan()
        next_unit = bind_session(env, session) if bind_session else None
        await session.run(
            scope,
            next_unit or (lambda: invoke(env)),
            lambda state: _snapshot_webtransport_trace(app, state),
        )
    else:
        await invoke(env)


_MAX_SESSION_SNAPSHOTS = 16


def _snapshot_webtransport_trace(app: Any, state: dict[str, Any]) -> None:
    trace = state.get("trace")
    if isinstance(trace, list):
        latest = app._webtransport_trace_latest = list(trace)
        snapshots = getattr(app, "_webtransport_trace_snapshots", None)
        if not isinstance(snapshots, list):
            snapshots = app._webtransport_trace_snapshots = []
        # One snapshot per session, never a growing series of prefixes.
        snapshots.append(latest)
        del snapshots[:-_MAX_SESSION_SNAPSHOTS]


async def invoke_with_channel(
    impl, services, *, env, ctx, plan, packed_plan, observer=None
):
    """Run the selected invocation between channel ingress and completion."""

    scope = getattr(env, "scope", None)
    kind = None
    if isinstance(scope, dict):
        kind = protocol_scope.scope_type(scope)
        if kind == "websocket":
            ctx["link_operation"] = getattr(impl, "link_operation", None)
            ctx["bind_operation"] = getattr(
                getattr(impl, "selectors", None), "rpc_operation", None
            )
        if kind == "webtransport":
            from tigrbl_atoms.atoms.transport.asgi_channel import (
                webtransport_scope_state,
            )
            from .webtransport_selection import lane_defaults

            session = webtransport_scope_state(scope).get("session_plan")
            if session is not None and not session.linked:
                session.lane_defaults = lane_defaults(plan, scope["path"])
                session.linked = True
        state = scope.get("state", {})
        cached = state.get("_tigrbl_transport_identity") if kind == "http" and isinstance(state, dict) else None
        identity = cached.copy() if isinstance(cached, dict) else prepare_transport_identity(scope, scope_type=kind)
        batch_item = (
            state.get("_tigrbl_rpc_batch_item") if isinstance(state, dict) else None
        )
        if isinstance(batch_item, dict):
            identity.update(batch_item)
        temp = ctx.get("temp")
        if isinstance(temp, dict) and identity:
            temp["identity"] = identity
    if kind == "http" and getattr(plan, "has_http_invocations", False):
        from .invocation_records import http_mount, http_record

        mount = http_mount(plan, scope)
        if mount is not None:
            if batch_item is not None:
                return await http_record(env, ctx, mount, impl, None)
            completion = HttpCompletion()
            try:
                return await http_record(env, ctx, mount, impl, completion)
            finally:
                await asgi.complete_channel(env, ctx, http_completion=completion)
    if observer is None:
        observer = observe_http_completion(env, kind=kind)
    with observer as http_completion:
        try:
            skip_channel_prelude = bool(
                impl.should_skip_channel_prelude(
                    runtime=services,
                    env=env,
                    ctx=ctx,
                    plan=plan,
                    packed_plan=packed_plan,
                )
            )
            if not skip_channel_prelude:
                await asgi.prepare_channel_context(env, ctx, scope_type=kind or None)
                if isinstance(scope, dict) and kind == "websocket":
                    from .websocket_records import (
                        dispatch_socket,
                        socket_route,
                        session_entry,
                    )

                    channel = ctx["channel"]
                    entry = session_entry(plan, channel)
                    if entry is not None:
                        try:
                            return await entry(ctx)
                        finally:
                            await asgi.complete_channel(env, ctx)
                    row = socket_route(plan, channel)
                    if row is not None:
                        if "invocation" in row:
                            from .invocation_records import bind_stream

                            return await dispatch_socket(
                                env, ctx, row, bind_stream(impl, row["invocation"], "WebSocket")
                            )
                        bind = getattr(impl, "bind_scope", None)
                        create = (
                            bind(env) if bind and row["lifetime"] == "record" else None
                        )

                        async def execute(current):
                            if create:
                                temp = current["temp"]
                                temp["hot_ctx"] = create(temp)
                            return await impl.invoke(
                                runtime=services,
                                env=env,
                                ctx=current,
                                plan=plan,
                                packed_plan=packed_plan,
                            )

                        return await dispatch_socket(env, ctx, row, execute)
            result = await impl.invoke(
                runtime=services,
                env=env,
                ctx=ctx,
                plan=plan,
                packed_plan=packed_plan,
            )
        finally:
            if http_completion is not None:
                await asgi.complete_channel(env, ctx, http_completion=http_completion)
    if http_completion is None and not skip_channel_prelude:
        await asgi.complete_channel(env, ctx)
    return result


class _HttpBindings:
    """Ordered REST bindings. An ineligible match is a barrier, never a miss."""

    def __init__(self, plan, impl):
        packed = plan.packed
        self.exact = {}
        self.templates = {}
        self.reserved = {
            str(path).rstrip("/") or "/"
            for path in __JSONRPC_DEFAULT_ENDPOINT_MAPPINGS__.values()
        }
        self.routes = packed.rest_exact_route_to_program

        def bind(index):
            if type(index) is not int or not 0 <= index < len(packed.hot_op_plans):
                return None
            op = packed.hot_op_plans[index]
            if (
                op is None
                or op.target != "custom"
                or op.param_shape_id != -1
                or op.requires_db is True
                or op.tx_scope not in ("inherit", "none")
                or op.db_acquire_hint != "resolver"
                or op.direct_operation is not None
                or op.direct_session_runner is not None
            ):
                return None
            return impl.link_http_operation(packed, index)

        for (method, path), index in self.routes.items():
            if (
                (path.rstrip("/") or "/") in self.reserved
                or plan.rest_exact_request_json.get(f"{method} {path}") is not None
                or impl.selectors.exact_route(packed, method, path) != index
            ):
                continue
            entry = bind(index)
            if entry is not None:
                self.exact[method, path] = entry

        for proto, bucket in plan.proto_indices.items():
            if not proto.endswith(".rest"):
                continue
            for row in bucket.get("templated", ()):
                method = row.get("method")
                pattern = row.get("pattern")
                selector = row.get("selector")
                if (
                    not method
                    or not callable(getattr(pattern, "match", None))
                    or not selector
                ):
                    # Wildcard or unknown selectors require canonical matching.
                    self.templates.clear()
                    return
                entry = None
                index = _lookup_op_index(plan, proto, selector)
                if (
                    index == row.get("meta_index")
                    and bucket.get("request_json", {}).get(selector) is None
                ):
                    entry = bind(index)
                self.templates.setdefault(method, []).append(
                    (pattern.match, tuple(row.get("names") or ()), entry)
                )

    def match(self, method, path):
        if (method, path) in self.routes or path in self.reserved or path.endswith("/"):
            return None, None
        for match, names, entry in self.templates.get(method, ()):
            found = match(path)
            if found is not None:
                return entry, dict(zip(names, found.groups()))
        return None, None


class KernelAsgiApp:
    """A kernel entry point configured for one application."""

    def __init__(self, app: Any, services: Any) -> None:
        self.app = app
        self.services = services
        self._http_cache = (None, None, None)

    def link_http(self, plan, impl):
        """Rebuild on plan or executor changes. Never cache request paths."""
        entries = None
        if (
            getattr(plan, "packed", None) is not None
            and not getattr(plan, "has_http_invocations", False)
            and getattr(impl, "supports_linked_http", False) is True
        ):
            entries = _HttpBindings(plan, impl)
        self._http_cache = (plan, impl, entries)
        return entries

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await dispatch_scope(
            self.app,
            scope,
            receive,
            send,
            select=select_asgi_ingress,
            invoke=self.invoke,
            bind_session=self._bind_session if self.services is not None else None,
        )

    def _context_seed(self, env, plan):
        app = self.app
        return {
            "app": app,
            "router": app,
            "raw": env,
            "env": env,
            "kernel_plan": plan,
            "plan": plan,
            "packed_plan": getattr(plan, "packed", None),
        }

    def _bind_session(self, env, session):
        from tigrbl_atoms.atoms.ingress.identity import bind_transport_identity
        from tigrbl_atoms.atoms.transport import asgi
        from tigrbl_atoms.atoms.transport.asgi._asgi_context import (
            bind_webtransport_channel,
        )
        from tigrbl_atoms.atoms.ingress.route import project_webtransport_program
        from .webtransport_selection import WebTransportBindings

        services = self.services
        impl = services.executors.get(services.default_executor)
        bind_scope = getattr(impl, "bind_scope", None)
        if bind_scope is None:
            return None
        plan = services.kernel.kernel_plan(self.app)
        seed = self._context_seed(env, plan)
        scope = env.scope
        create = bind_scope(env)
        projected = getattr(create, "projected", create)
        prepare = bind_webtransport_channel(env)
        bindings = WebTransportBindings.for_path(plan, scope["path"])
        from tigrbl_atoms.atoms.transport.asgi._asgi_webtransport import (
            bind_webtransport_events,
        )

        bind_webtransport_events(env, seed)
        session.lane_defaults = dict(bindings.lane_defaults)
        session.linked = True

        carrier = bind_transport_identity(scope)

        async def receive_unit(event=None, *, initial_event=None):
            temp = {"identity": carrier()}
            ctx = dict(seed, temp=temp)
            if initial_event is not None:
                ctx["_initial_event"] = initial_event
            if event is not None:
                ctx["_stream_event"] = event
            await prepare(ctx)
            return ctx

        from .packed_access import BoundOperation

        links = {}
        select_message = bindings.select
        invoke = impl.invoke
        link = getattr(impl, "link_operation", None)
        bind = getattr(getattr(impl, "selectors", None), "rpc_operation", None)

        async def execute(ctx, message):
            temp = ctx["temp"]
            atoms = temp.get("_record_atoms")
            if atoms is None:
                selection = select_message(message)
            else:
                with atoms.measure("dispatch.resolve", "INGRESS_DISPATCH"):
                    selection = select_message(message)
            hot = projected(temp) if selection.program_id >= 0 else create(temp)
            project_webtransport_program(ctx, env, temp, hot, message, selection)
            if selection.rpc_envelope is not None and selection.program_id >= 0:
                index = selection.program_id
                if index not in links:
                    links[index] = (
                        bind(plan, index, link)
                        if bind is not None
                        else BoundOperation.resolve(plan, index, link)
                    )
                temp["_bound_operation"] = links[index]
            temp["hot_ctx"] = hot
            await invoke(
                runtime=services,
                env=env,
                ctx=ctx,
                plan=plan,
                packed_plan=seed["packed_plan"],
            )

        if bindings.owned:
            from .stream_dispatch import dispatch_streams

            mount = bindings.owned.get("bidi_stream", {}).get("invocation")
            if mount is not None:
                from .invocation_records import bind_stream

                execute = bind_stream(impl, mount, "WebTransport")
                if hasattr(prepare, "bind_record"):
                    receive_unit.bind_record = lambda stream: prepare.bind_record(
                        stream, seed, carrier
                    )

            async def run_streams():
                await dispatch_streams(env, bindings.owned, receive_unit, execute)

            return run_streams

        receive = session.bind_receive(env, receive_unit)

        from .trace import AtomTrace

        tracing = (
            getattr(services, "trace_atoms", False)
            and getattr(services, "trace_sink", None) is not None
        )

        async def next_unit():
            if tracing:
                atoms = AtomTrace()
                with atoms.measure("transport.receive_decode", "INGRESS_BEGIN"):
                    ctx = await receive()
                if ctx is not None:
                    ctx["temp"]["_record_atoms"] = atoms
            else:
                ctx = await receive()
            if ctx is None:
                return
            # Eager drain may observe disconnect alongside a final payload.
            message = ctx.get("channel_message") or {}
            if message.get("type") == "webtransport.disconnect":
                await asgi.send_transport_via_channel(env, ctx)
            else:
                await execute(ctx, message)
            await asgi.complete_channel(env, ctx, scope_type="webtransport")

        return next_unit

    async def invoke(self, env: GwRawEnvelope) -> None:
        plan = self.services.kernel.kernel_plan(self.app)
        services = self.services
        scope = env.scope
        impl = services.executors.get(services.default_executor)
        if impl is None:
            raise KeyError(f"Unknown executor: {services.default_executor}")
        entries = None
        if (
            type(env.scope) is dict
            and scope.get("_tigrbl_asgi_ingress_plan") is _INGRESS_PLANS[AsgiScopeKind.HTTP]
            and getattr(services, "trace_sink", None) is None
            and not getattr(services, "trace_atoms", False)
            and getattr(services, "compile_atom_runs", True)
        ):
            cached_plan, cached_impl, entries = self._http_cache
            if cached_plan is not plan or cached_impl is not impl:
                entries = self.link_http(plan, impl)
            if entries is not None:
                state = scope.get("state")
                if (
                    type(state) is dict
                    and "method" in scope
                    and "path" in scope
                    and "_tigrbl_rpc_batch_item" not in state
                    and "_tigrbl_transport_identity" in state
                    and type(method := scope["method"]) is str
                    and type(path := scope["path"]) is str
                ):
                    entry = entries.exact.get((method, path))
                    params = None
                    if entry is None and entries.templates:
                        entry, params = entries.match(method, path)
                    if entry is not None:
                        fields = {"app": self.app}
                        completion = HttpCompletion()
                        try:
                            done = await entry(env, fields, params, completion)
                        except BaseException:
                            await finish_http_completion(scope, fields, completion)
                            raise
                        if done:
                            # There is no channel or context to publish on a closed
                            # route. Only explicitly deferred actions observe completion.
                            if HTTP_ACTIONS in scope["state"]:
                                await finish_http_completion(scope, fields, completion)
                            return
                        # Continue with the same fence, including any failed send.
                        observer = observe_http_completion(
                            env, kind="http", completion=completion
                        )
                        return await self._invoke_context(
                            env, plan, impl, fields, observer
                        )
        return await self._invoke_context(env, plan, impl)

    async def _invoke_context(self, env, plan, impl, fields=None, observer=None):
        ctx = self._context_seed(env, plan)
        if fields:
            ctx.update(fields)
        ctx["temp"] = {}
        await invoke_with_channel(
            impl,
            self.services,
            env=env,
            ctx=ctx,
            plan=plan,
            packed_plan=ctx["packed_plan"],
            observer=observer,
        )


async def execute_plan(
    services: Any,
    *,
    executor: str | None = None,
    env: Any,
    ctx: Any,
    plan: Any,
    packed_plan: Any | None = None,
) -> Any:
    selected = executor or services.default_executor
    impl = services.executors.get(selected)
    if impl is None:
        raise KeyError(f"Unknown executor: {selected}")
    return await invoke_with_channel(
        impl, services, env=env, ctx=ctx, plan=plan, packed_plan=packed_plan
    )
