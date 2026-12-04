# tigrbl/_concrete/tigrbl_app.py
from __future__ import annotations

from tigrbl_typing.trace import TraceSink

import asyncio
import copy
import inspect
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from ._app import App as _App
from .tigrbl_router import TigrblRouter
from tigrbl_core._spec.op_spec import OpSpec, _get_decorated_op_spec
from tigrbl_core._spec.engine_spec import EngineCfg
from tigrbl_concrete._concrete import engine_resolver as _resolver
from tigrbl_concrete.ddl import initialize as _ddl_initialize
from tigrbl_concrete._mapping.router.common import (
    AttrDict,
    _default_prefix,
)
from tigrbl_concrete._mapping.router.include import (
    _authentication_dependency,
    _security_dependencies,
)
from tigrbl_concrete._mapping.router.rpc import rpc_call as _rpc_call
from tigrbl_concrete._mapping.model import rebind as _rebind, bind as _bind
from tigrbl_concrete.system import mount_diagnostics as _mount_diagnostics
from tigrbl_concrete.system import mount_healthz_uix as _mount_healthz_uix
from warnings import warn

from tigrbl_concrete.system import mount_zdoc as _mount_zdoc
from tigrbl_concrete.system import mount_openapi as _mount_openapi
from tigrbl_concrete.system import mount_openrpc as _mount_openrpc
from tigrbl_concrete.system import mount_swagger as _mount_swagger
from tigrbl_concrete.system import mount_json_schema as _mount_json_schema
from tigrbl_concrete.system import mount_static as _mount_static
from tigrbl_concrete.system import build_json_schema_bundle as _build_json_schema_bundle
from tigrbl_concrete.system import build_openrpc_spec as _build_openrpc_spec
from tigrbl_concrete.system.docs import build_openapi as _build_openapi
from ._op_registry import get_registry
from ._route import (
    ROUTE_OPS_MODEL_NAME,
    add_jsonrpc_mount,
    compile_path,
    prefix_model_bindings as _prefix_model_bindings,
    upsert_route_opspec,
)
from ._websocket import WebSocketRoute
from ._table_registry import TableRegistry
from tigrbl_core._spec.app_spec import AppSpec
from tigrbl_core._spec.app_spec import _seqify, normalize_app_spec
from tigrbl_core._spec.path_spec import PathSpec
from tigrbl_core._spec.well_known_spec import well_known_path
from tigrbl_concrete._mapping.appspec import (
    install_appspec_engine_inventory,
    lower_concrete_engine_inputs,
    lower_appspec_routers,
)
from tigrbl_core.config.constants import (
    DEFAULT_ROOT_RESPONSE,
    TIGRBL_DEFAULT_ROOT_ALIAS,
    TIGRBL_DEFAULT_ROOT_METHOD,
    TIGRBL_DEFAULT_ROOT_PATH,
    TIGRBL_GET_DB_ATTR,
    TIGRBL_ALLOW_ANON_ATTR,
    __JSONRPC_DEFAULT_ENDPOINT__,
)
from tigrbl_concrete.system.favicon import FAVICON_PATH, mount_favicon
from ._execution_backend import normalize_execution_backend as _normalize_execution_backend


# optional compat: legacy transactional decorator
try:
    from .compat.transactional import transactional as _txn_decorator
except Exception:  # pragma: no cover
    _txn_decorator = None


async def _default_root_endpoint() -> dict[str, Any]:
    return dict(DEFAULT_ROOT_RESPONSE)


class TigrblApp(_App):
    """
    Monolithic facade that owns:
      • containers (tables, schemas, handlers, hooks, rpc, rest, routers, columns, table_config, core proxies)
      • table inclusion (REST + RPC wiring)
      • JSON-RPC / diagnostics mounting
      • (optional) legacy-friendly helpers (transactional decorator, auth flags)

    It composes v3 primitives; you can still use the functions directly if you prefer.
    """

    TITLE = "TigrblApp"
    VERSION = "0.1.0"
    LIFESPAN = None
    MIDDLEWARES: Sequence[Any] = ()
    ROUTERS: Sequence[Any] = ()
    TABLES: Sequence[Any] = ()

    # --- optional auth knobs recognized by some middlewares/dispatchers (kept for back-compat) ---
    _authn: Any = None
    _allow_anon: bool = True
    _authorize: Any = None
    _optional_authn_dep: Any = None
    _allow_anon_ops: set[str] = set()
    _event_handlers: Dict[str, list[Callable[..., Any]]]

    mount_favicon = mount_favicon

    @classmethod
    def define(cls, **kwargs) -> type[AppSpec]:
        """Define declarative app configuration through the canonical factory."""
        from tigrbl_concrete.factories.app import defineAppSpec

        return defineAppSpec(**kwargs)

    @classmethod
    def derive(cls, **kwargs) -> type[TigrblApp]:
        """Derive an app class through the canonical factory."""
        from tigrbl_concrete.factories.app import deriveApp

        return deriveApp(**kwargs)

    @staticmethod
    def _collect_declared_tables(owner: type) -> tuple[Any, ...]:
        collected: list[Any] = []
        seen: set[int] = set()
        for base in owner.__mro__:
            if "TABLES" not in base.__dict__:
                continue
            for table in tuple(base.__dict__.get("TABLES", ()) or ()):
                marker = id(table)
                if marker in seen:
                    continue
                seen.add(marker)
                collected.append(table)
        return tuple(collected)

    @classmethod
    def from_spec(
        cls, spec: AppSpec, *, trace_sink: TraceSink | None = None, realtime_broker: Any = None,
        trace_atoms: bool = False,
    ) -> "TigrblApp":
        """Materialize an app instance from an :class:`~tigrbl.AppSpec`."""
        spec = lower_concrete_engine_inputs(spec)
        spec = normalize_app_spec(spec)
        spec_tables = tuple(spec.tables or ())
        diagnostics = {}
        if trace_sink is not None:
            diagnostics["trace_sink"] = trace_sink
        if trace_atoms:
            diagnostics["trace_atoms"] = True
        if realtime_broker is not None:
            diagnostics["realtime_broker"] = realtime_broker
        app = cls(
            **diagnostics,
            engine=spec.engine,
            jsonrpc_prefix=spec.jsonrpc_prefix,
            system_prefix=spec.system_prefix,
            title=spec.title,
            version=spec.version,
            lifespan=spec.lifespan,
            execution_backend=getattr(spec, "execution_backend", None),
        )
        setattr(app, "_tigrbl_app_spec", spec)
        setattr(
            app,
            "_tigrbl_path_specs",
            tuple(
                PathSpec(
                    path=well_known_path(resource.name),
                    kind="well-known",
                    well_known=resource,
                )
                for resource in tuple(getattr(spec, "well_known", ()) or ())
            ),
        )
        setattr(app, "_tigrbl_docs_payloads", {})
        setattr(app, "_tigrbl_docs_uix", {})
        install_appspec_engine_inventory(app, spec)
        existing_tables = dict(getattr(app, "tables", {}) or {})
        table_registry = TableRegistry(tables=spec_tables)
        for name, table in existing_tables.items():
            table_registry.setdefault(name, table)
        app._table_registry = table_registry
        app.tables = AttrDict(table_registry)

        async def _initialize_from_spec() -> None:
            initialized = app.initialize(tables=spec_tables)
            if inspect.isawaitable(initialized):
                await initialized

        app.add_event_handler("startup", _initialize_from_spec)

        has_jsonrpc_binding = any(
            getattr(binding, "proto", "") == "http.jsonrpc"
            for table in tuple(spec.tables or ())
            for op_spec in tuple(getattr(table, "__tigrbl_ops__", ()) or ())
            for binding in tuple(getattr(op_spec, "bindings", ()) or ())
        )
        if has_jsonrpc_binding:
            app.mount_jsonrpc(prefix=spec.jsonrpc_prefix)
        lower_appspec_routers(app, spec)
        return app

    def __init__(
        self,
        *,
        engine: EngineCfg | None = None,
        routers: Sequence[Any] | None = None,
        mount_system: bool | None = None,
        profile: str | None = None,
        jsonrpc_prefix: str | None = None,
        system_prefix: str | None = None,
        favicon_path: str | Path = FAVICON_PATH,
        router_hooks: Mapping[str, Iterable[Callable]]
        | Mapping[str, Mapping[str, Iterable[Callable]]]
        | None = None,
        execution_backend: str | None = None,
        warmup_on_startup: bool = True,
        startup_migrations: Callable[[], Any] | None = None,
        **asgi_kwargs: Any,
    ) -> None:
        title = asgi_kwargs.pop("title", None)
        if title is not None:
            self.TITLE = title
            asgi_kwargs["title"] = title
        version = asgi_kwargs.pop("version", None)
        if version is not None:
            self.VERSION = version
            asgi_kwargs["version"] = version
        lifespan = asgi_kwargs.pop("lifespan", None)
        if lifespan is not None:
            self.LIFESPAN = lifespan
            asgi_kwargs["lifespan"] = lifespan
        super().__init__(engine=engine, **asgi_kwargs)
        self._authn = None
        self._allow_anon = True
        self._authorize = None
        self._optional_authn_dep = None
        self._allow_anon_ops: set[str] = set()
        self._mounted_security_routers: dict[type, list[TigrblRouter]] = {}
        self._middlewares: list[tuple[Any, dict[str, Any]]] = []
        self.middlewares = _seqify(getattr(self, "MIDDLEWARES", ()))
        declared_tables = self._collect_declared_tables(self.__class__)
        self._table_registry = TableRegistry(tables=declared_tables)
        self._favicon_path = favicon_path
        for mw in self.middlewares:
            mw_cls = getattr(mw, "cls", mw.__class__)
            self.add_middleware(mw_cls, **getattr(mw, "kwargs", {}))
        self._default_router: TigrblRouter | None = None
        self.jsonrpc_prefix = (
            jsonrpc_prefix
            if jsonrpc_prefix is not None
            else getattr(
                self,
                "jsonrpc_prefix",
                getattr(self, "JSONRPC_PREFIX", "/rpc"),
            )
        )
        self.system_prefix = (
            system_prefix
            if system_prefix is not None
            else getattr(
                self,
                "system_prefix",
                getattr(self, "SYSTEM_PREFIX", "/system"),
            )
        )
        if mount_system is None:
            mount_system = str(profile or "").lower() != "minimal"
        self.mount_system = bool(mount_system)
        self.execution_backend = _normalize_execution_backend(execution_backend)
        self._warmup_on_startup = bool(warmup_on_startup)
        self._runtime_boot_warm_revision: int | None = None

        # public containers (mirrors used by bindings.router)
        self.schemas = SimpleNamespace()
        self.handlers = SimpleNamespace()
        self.hooks = _seqify(getattr(self, "HOOKS", ()))
        self.state = SimpleNamespace()
        self.rpc = SimpleNamespace()
        self.rest = SimpleNamespace()
        self.routers: Dict[str, Any] = {}
        self.websocket_routes: list[WebSocketRoute] = []
        self._static_mounts: list[dict[str, str]] = []
        self._jsonrpc_endpoint_mounts: dict[str, str] = {}
        self._tigrbl_runtime_resolve_provider = _resolver.resolve_provider
        self._tigrbl_runtime_acquire_db = _resolver.acquire
        self.tables = AttrDict(self._table_registry)
        self.columns: Dict[str, Tuple[str, ...]] = {}
        self.table_config: Dict[str, Dict[str, Any]] = {}
        self.core = SimpleNamespace()
        self.core_raw = SimpleNamespace()
        self._install_favicon()
        initial_routers = list(_seqify(getattr(self, "ROUTERS", ())))
        self._event_handlers = {
            "startup": [],
            "shutdown": [],
        }

        self._has_startup_migrations = startup_migrations is not None
        self._migration_startup_pending = self._has_startup_migrations
        if startup_migrations is not None:
            async def migrate_before_serving() -> None:
                await asyncio.to_thread(startup_migrations)

            self.add_event_handler("startup", migrate_before_serving)

        # Router-level hooks map (merged into each table at include-time; precedence handled in bindings.hooks)
        self._router_hooks_map = copy.deepcopy(router_hooks) if router_hooks else None
        self._install_default_root()
        if self.mount_system:
            self.mount_openapi(path="/openapi.json")
            _mount_swagger(self, path="/docs")
            self.attach_diagnostics(prefix=self.system_prefix)
            self.mount_healthz_uix(path="/healthz")
            self.mount_openrpc(path="/openrpc.json")
            self.mount_zdoc()
            self.mount_zdoc(path="/lens", name="__lens__")
            self.mount_json_schema(path="/schemas.json")
        if routers:
            initial_routers.extend(list(routers))
        if initial_routers:
            self.include_routers(initial_routers)
        self._base_routes = list(self.routes)

        declared_table_models = []
        seen_declared_table_ids: set[int] = set()
        for model in self._table_registry.values():
            if not isinstance(model, type):
                continue
            model_id = id(model)
            if model_id in seen_declared_table_ids:
                continue
            seen_declared_table_ids.add(model_id)
            declared_table_models.append(model)
        if declared_table_models:
            self.include_tables(declared_table_models)

        if (
            self._has_local_op_declarations()
            and self.__class__.__name__ not in self._table_registry
        ):
            self.include_table(self.__class__)

    def _has_local_op_declarations(self) -> bool:
        """Return True when the app subclass declares op_alias/op_ctx operations."""
        app_cls = self.__class__
        if getattr(app_cls, "__tigrbl_ops__", ()):
            return True

        for attr in app_cls.__dict__.values():
            fn = getattr(attr, "__func__", attr)
            if _get_decorated_op_spec(fn) is not None:
                return True
        return False

    @property
    def event_handlers(self) -> Dict[str, list[Callable[..., Any]]]:
        """Expose registered startup and shutdown callbacks by event name."""
        return self._event_handlers

    @property
    def on_startup(self) -> list[Callable[..., Any]]:
        """Compatibility alias for startup handlers list."""
        return self._event_handlers["startup"]

    @property
    def on_shutdown(self) -> list[Callable[..., Any]]:
        """Compatibility alias for shutdown handlers list."""
        return self._event_handlers["shutdown"]

    def add_event_handler(
        self,
        event_type: str,
        handler: Callable[..., Any],
    ) -> None:
        """Register a startup or shutdown handler."""
        if event_type not in self._event_handlers:
            raise ValueError(
                f"Unsupported event type '{event_type}'. "
                f"Expected one of: {tuple(self._event_handlers.keys())}."
            )
        self._event_handlers[event_type].append(handler)

    def on_event(
        self, event_type: str
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator form of :meth:`add_event_handler`."""

        def _decorator(handler: Callable[..., Any]) -> Callable[..., Any]:
            self.add_event_handler(event_type, handler)
            return handler

        return _decorator

    async def run_event_handlers(self, event_type: str) -> None:
        """Execute registered handlers for an event type in registration order."""
        if event_type not in self._event_handlers:
            raise ValueError(
                f"Unsupported event type '{event_type}'. "
                f"Expected one of: {tuple(self._event_handlers.keys())}."
            )
        for handler in self._event_handlers[event_type]:
            result = handler()
            if inspect.isawaitable(result):
                await result

    def add_middleware(self, middleware_class: Any, **options: Any) -> None:
        self._middlewares.append((middleware_class, options))

    def _install_favicon(self) -> None:
        self.mount_favicon(file_path=self._favicon_path)

    def _install_default_root(self) -> None:
        self.add_route(
            TIGRBL_DEFAULT_ROOT_PATH,
            _default_root_endpoint,
            methods=[TIGRBL_DEFAULT_ROOT_METHOD],
            name=TIGRBL_DEFAULT_ROOT_ALIAS,
            include_in_schema=False,
            inherit_owner_dependencies=False,
            tigrbl_default_root=True,
        )

    # ------------------------- internal helpers -------------------------

    @staticmethod
    def _merge_router_hooks_into_table(table: type, hooks_map: Any) -> None:
        """
        Install Router-level hooks on the table so the binder can see them.
        Accepted shapes:
            {phase: [fn, ...]}                           # global, all aliases
            {alias: {phase: [fn, ...]}, "*": {...}}      # per-alias + wildcard
        If the table already has __tigrbl_router_hooks__, we shallow-merge keys.
        """
        if not hooks_map:
            return
        existing = getattr(table, "__tigrbl_router_hooks__", None)
        if existing is None:
            setattr(table, "__tigrbl_router_hooks__", copy.deepcopy(hooks_map))
            return

        # shallow merge (alias or phase keys); values are lists we extend
        merged = copy.deepcopy(existing)
        for k, v in (hooks_map or {}).items():
            if k not in merged:
                merged[k] = copy.deepcopy(v)
            else:
                # when both are dicts, merge phase lists
                if isinstance(v, Mapping) and isinstance(merged[k], Mapping):
                    for ph, fns in v.items():
                        merged[k].setdefault(ph, [])
                        merged[k][ph] = list(merged[k][ph]) + list(fns or [])
                else:
                    # fallback: prefer table-local value, then append router-level
                    if isinstance(merged[k], list):
                        merged[k] = list(merged[k]) + list(v or [])
                    else:
                        merged[k] = v
        setattr(table, "__tigrbl_router_hooks__", merged)

    # ------------------------- primary operations -------------------------

    def _ensure_default_router(self) -> TigrblRouter:
        """Create and register the app-scoped default Router when needed."""
        if self._default_router is None:
            self._default_router = TigrblRouter(
                engine=self.engine,
                jsonrpc_prefix=self.jsonrpc_prefix,
                system_prefix=self.system_prefix,
                router_hooks=self._router_hooks_map,
                dependencies=list(getattr(self, "dependencies", ()) or ()),
            )
            # Mirror current app auth knobs onto the default Router.
            self._default_router.set_auth(
                authn=self._authn,
                allow_anon=self._allow_anon,
                authorize=self._authorize,
                optional_authn_dep=self._optional_authn_dep,
            )
            self.include_router(self._default_router)
        return self._default_router

    def include_table(
        self, table: type, *, prefix: str | None = None, mount_router: bool = True
    ) -> Tuple[type, Any]:
        """
        Include a table through an internal ``TigrblRouter`` mounted on this app.
        """
        default_router = self._ensure_default_router()

        result = default_router.include_table(
            table,
            prefix=prefix,
            mount_router=False,
        )
        if mount_router:
            _, router = result
            if router is not None:
                mount_prefix = prefix if prefix is not None else _default_prefix(table)
                self.include_router(router, prefix=mount_prefix)
        self._sync_default_router_namespaces()
        self._auto_mount_jsonrpc_if_bound()
        return result

    def include_tables(
        self,
        tables: Sequence[type],
        *,
        base_prefix: str | None = None,
        mount_router: bool = True,
    ) -> Dict[str, Any]:
        default_router = self._ensure_default_router()

        result = default_router.include_tables(
            tables,
            base_prefix=base_prefix,
            mount_router=False,
        )
        if mount_router:
            for table in tables:
                router = getattr(
                    getattr(table, "rest", SimpleNamespace()),
                    "router",
                    None,
                )
                if router is None:
                    continue
                mount_prefix = (
                    f"{base_prefix}{_default_prefix(table)}"
                    if base_prefix is not None
                    else _default_prefix(table)
                )
                self.include_router(router, prefix=mount_prefix)
        self._sync_default_router_namespaces()
        self._auto_mount_jsonrpc_if_bound()
        return result

    def _auto_mount_jsonrpc_if_bound(self) -> None:
        has_rpc_binding = any(
            getattr(binding, "proto", "") == "http.jsonrpc"
            for table in tuple(getattr(self, "tables", {}).values())
            for op_spec in tuple(getattr(getattr(table, "ops", None), "all", ()) or ())
            for binding in tuple(getattr(op_spec, "bindings", ()) or ())
        )
        if has_rpc_binding:
            self.mount_jsonrpc()

    def _sync_default_router_namespaces(self) -> None:
        """Mirror the auto-created Router registries onto the app facade."""
        if self._default_router is None:
            return
        existing_tables = dict(getattr(self, "tables", {}) or {})
        self.schemas = self._default_router.schemas
        self.handlers = self._default_router.handlers
        self.hooks = self._default_router.hooks
        self.rpc = self._default_router.rpc
        self.rest = self._default_router.rest
        self.routers = self._default_router.routers
        self._table_registry = self._default_router.tables
        self.tables = self._default_router.tables
        self.columns = self._default_router.columns
        self.table_config = self._default_router.table_config
        self.core = self._default_router.core
        self.core_raw = self._default_router.core_raw

        # Preserve app-level system models (for docs/metadata runtime ops) that
        # may have been mounted before the default router existed.
        for model_name, model in existing_tables.items():
            self.tables.setdefault(model_name, model)
            self._default_router.tables.setdefault(model_name, model)

    def include_router(
        self,
        router: Any,
        *,
        prefix: str | None = None,
        mount_router: bool = True,
    ) -> Any:
        """Mount a Router and mirror mounted routes into runtime op metadata."""

        def _normalize_mount_prefix(value: str | None) -> str:
            if not value:
                return ""
            token = str(value).strip()
            if not token:
                return ""
            if not token.startswith("/"):
                token = f"/{token}"
            return token.rstrip("/")

        mount_prefix = _normalize_mount_prefix(
            prefix if prefix is not None else getattr(router, "prefix", None)
        )
        for ws_route in list(getattr(router, "websocket_routes", ()) or []):
            path_template = ws_route.path_template
            if mount_prefix:
                path_template = f"{mount_prefix}{path_template}" if path_template != "/" else (mount_prefix or "/")
            pattern, param_names = compile_path(path_template)
            self.websocket_routes.append(
                replace(ws_route, path_template=path_template, pattern=pattern, param_names=param_names)
            )
        for mount in list(getattr(router, "_static_mounts", ()) or []):
            mount_path = str(mount.get("path") or "/")
            if mount_prefix:
                mount_path = f"{mount_prefix}{mount_path}" if mount_path != "/" else (mount_prefix or "/")
            self._static_mounts.append({"path": mount_path.rstrip("/") or "/", "directory": str(mount.get("directory") or "")})

        if isinstance(self.routers, dict):
            key = (
                getattr(router, "name", None)
                or getattr(router, "__name__", None)
                or str(id(router))
            )
            existing = self.routers.get(key)
            if existing is not router:
                if existing is None:
                    self.routers[key] = router
                else:
                    self.routers[f"{key}:{id(router)}"] = router
        else:
            if router not in self.routers:
                self.routers.append(router)
        router_engine = getattr(router, "engine", None)
        if router_engine is not None and getattr(self, "engine", None) is None:
            self.engine = router_engine
            _resolver.register_router(self, router_engine)
            if _resolver.resolve_provider() is None:
                _resolver.set_default(router_engine)

        router_tables = getattr(router, "tables", None)
        if isinstance(router_tables, dict) and router_tables:
            resolved_tables: Dict[str, type] = {}
            core_ns = getattr(router, "core", None)
            for name, table in router_tables.items():
                model = table if isinstance(table, type) else None
                if model is None and core_ns is not None:
                    core_proxy = getattr(core_ns, name, None)
                    model = getattr(core_proxy, "_model", None)
                if isinstance(model, type):
                    resolved_tables[name] = model
                    resolved_tables.setdefault(getattr(model, "__name__", name), model)

            for name, table in resolved_tables.items():
                if name == ROUTE_OPS_MODEL_NAME or getattr(table, "__name__", None) == "TigrblRouteOps":
                    existing_route_ops = self.tables.get(ROUTE_OPS_MODEL_NAME)
                    if isinstance(existing_route_ops, type) and existing_route_ops is not table:
                        hooks = getattr(table, "hooks", None)
                        for spec in tuple(getattr(getattr(table, "ops", None), "all", ()) or ()):
                            handler_step = None
                            if hooks is not None:
                                hook_ns = getattr(hooks, getattr(spec, "alias", ""), None)
                                handler_steps = getattr(hook_ns, "HANDLER", None)
                                if handler_steps:
                                    handler_step = handler_steps[0]
                            upsert_route_opspec(self, spec, handler_step=handler_step)
                        table = self.tables.get(ROUTE_OPS_MODEL_NAME, existing_route_ops)
                    else:
                        self.tables[name] = table
                    self.tables[ROUTE_OPS_MODEL_NAME] = table
                    self.tables["TigrblRouteOps"] = table
                else:
                    self.tables.setdefault(name, table)
            if self._default_router is not None and self._default_router is not router:
                for name, table in resolved_tables.items():
                    if name == ROUTE_OPS_MODEL_NAME or getattr(table, "__name__", None) == "TigrblRouteOps":
                        route_ops_model = self.tables.get(ROUTE_OPS_MODEL_NAME, table)
                        self._default_router.tables[ROUTE_OPS_MODEL_NAME] = route_ops_model
                        self._default_router.tables["TigrblRouteOps"] = route_ops_model
                    else:
                        self._default_router.tables.setdefault(name, table)

        if self._default_router is not None and self._default_router is not router:
            incoming_get_db = getattr(router, "get_db", None)
            default_get_db = getattr(self._default_router, "get_db", None)
            if callable(incoming_get_db) and not callable(default_get_db):
                self._default_router.get_db = incoming_get_db
                for model in tuple(getattr(self, "tables", {}).values()):
                    if not isinstance(model, type):
                        continue
                    if not callable(getattr(model, TIGRBL_GET_DB_ATTR, None)):
                        setattr(model, TIGRBL_GET_DB_ATTR, incoming_get_db)

        route_models: Dict[str, type] = {}
        for route in getattr(router, "routes", ()):
            model = getattr(route, "tigrbl_model", None)
            if not isinstance(model, type):
                continue
            if not isinstance(model, type):
                continue
            model_name = getattr(model, "__name__", None)
            if isinstance(model_name, str) and model_name:
                route_models.setdefault(model_name, model)

        if route_models:
            for table in route_models.values():
                _prefix_model_bindings(table, mount_prefix)
            for name, table in route_models.items():
                self.tables.setdefault(name, table)
            if self._default_router is not None and self._default_router is not router:
                for name, table in route_models.items():
                    self._default_router.tables.setdefault(name, table)

        if not mount_router:
            return router
        if isinstance(router, TigrblRouter) and router is not self._default_router:
            router._mounted_auth_apps.add(self)
            for model in route_models.values():
                owners = self._mounted_security_routers.setdefault(model, [])
                if all(router is not owner for owner in owners):
                    owners.append(router)
        super().include_router(router, prefix=prefix)
        bump = getattr(self, "_bump_runtime_plan_revision", None)
        if callable(bump):
            bump()
        return router

    def mount_well_known(self, resources: Any, **kwargs: Any) -> tuple[str, ...]:
        from tigrbl_concrete.system.well_known import mount_well_known

        return mount_well_known(self, resources, **kwargs)

    def include_webhook(self, webhook: Any) -> None:
        """Mount an inbound webhook declaration on this app."""
        from .._mapping.appspec.path_lowering import mount_webhook

        mount_webhook(self, webhook)

    def include_routers(self, routers: Sequence[Any]) -> None:
        """Mount multiple Routers, supporting optional per-item prefixes."""
        for entry in routers:
            prefix = None
            router = entry
            if isinstance(entry, tuple) and entry:
                router = entry[0]
                if len(entry) > 1:
                    value = entry[1]
                    if isinstance(value, dict):
                        prefix = value.get("prefix")
                    elif isinstance(value, str):
                        prefix = value
            self.include_router(router, prefix=prefix)

    def initialize(
        self,
        *,
        schemas: Iterable[str] | None = None,
        sqlite_attachments: Mapping[str, str] | None = None,
        tables: Iterable[Any] | None = None,
    ):
        """Initialize DDL for the app and any attached Routers."""
        ddl_tables = tables
        if ddl_tables is None:
            table_registry = getattr(self, "tables", None)
            if isinstance(table_registry, Mapping):
                ddl_tables = tuple(
                    table
                    for table in table_registry.values()
                    if getattr(table, "__table__", None) is not None
                )
            elif table_registry is not None:
                ddl_tables = tuple(
                    table
                    for table in table_registry
                    if getattr(table, "__table__", None) is not None
                )
        try:
            result = _ddl_initialize(
                self,
                schemas=schemas,
                sqlite_attachments=sqlite_attachments,
                tables=ddl_tables,
            )
        except ValueError as exc:
            if str(exc) != "Engine provider is not configured":
                raise
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                result = None
            else:

                async def _noop() -> None:
                    return None

                result = _noop()

        router_results = []
        attached_routers = list(
            self.routers.values() if isinstance(self.routers, dict) else self.routers
        )
        for router in attached_routers:
            init = getattr(router, "initialize", None)
            if callable(init):
                try:
                    router_results.append(
                        init(
                            schemas=schemas,
                            sqlite_attachments=sqlite_attachments,
                        )
                    )
                except ValueError as exc:
                    if str(exc) != "Engine provider is not configured":
                        raise

        awaitables = [r for r in [result, *router_results] if inspect.isawaitable(r)]
        if not awaitables:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return None

            async def _noop() -> None:
                return None

            return _noop()

        async def _inner():
            for item in [result, *router_results]:
                if inspect.isawaitable(item):
                    await item

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(_inner())
            return None

        return loop.create_task(_inner())

    async def rpc_call(
        self,
        table_or_name: type | str,
        method: str,
        payload: Any = None,
        *,
        db: Any | None = None,
        request: Any = None,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Any:
        return await _rpc_call(
            self, table_or_name, method, payload, db=db, request=request, ctx=ctx
        )

    # ------------------------- extras / mounting -------------------------

    def mount_jsonrpc(
        self,
        *,
        prefix: str | None = None,
        endpoint: str = __JSONRPC_DEFAULT_ENDPOINT__,
    ) -> Any:
        if prefix is not None:
            self.jsonrpc_prefix = prefix
        endpoint = str(endpoint or __JSONRPC_DEFAULT_ENDPOINT__)

        router = self._ensure_default_router()
        base_prefix = self.jsonrpc_prefix.rstrip("/") or "/"
        candidate_paths = (
            base_prefix,
            f"{base_prefix}/" if base_prefix != "/" else "/",
        )
        for path in candidate_paths:
            add_jsonrpc_mount(self, path, endpoint=endpoint)
        return router

    def mount_json_schema(self, *, path: str = "/schemas.json") -> Any:
        return _mount_json_schema(self, path=path)

    def mount_static(self, *, directory: str | Path, path: str = "/static") -> Any:
        return _mount_static(self, directory=directory, path=path)

    def build_json_schema_bundle(self) -> Dict[str, Any]:
        return _build_json_schema_bundle(self)

    def websocket(self, path: str, **kwargs: Any) -> Callable[[Any], Any]:
        def _decorator(handler: Any) -> Any:
            from tigrbl_concrete.system.docs.runtime_ops import (
                register_runtime_websocket_route,
            )

            full_path = path if path.startswith("/") else f"/{path}"
            normalized_path = full_path.rstrip("/") or "/"
            pattern, param_names = compile_path(normalized_path)
            route_name = kwargs.get("name", getattr(handler, "__name__", "websocket"))
            framing = kwargs.get("framing", "text")
            self.websocket_routes.append(
                WebSocketRoute(
                    path_template=normalized_path,
                    pattern=pattern,
                    param_names=param_names,
                    handler=handler,
                    name=route_name,
                    protocol=str(kwargs.get("protocol", kwargs.get("proto", "ws"))),
                    exchange=str(
                        kwargs.get("exchange", "bidirectional_stream")
                    ),
                    framing=str(framing),
                    summary=kwargs.get("summary"),
                    description=kwargs.get("description"),
                    tags=kwargs.get("tags"),
                )
            )
            register_runtime_websocket_route(
                self,
                path=normalized_path,
                alias=route_name,
                endpoint=handler,
                protocol=str(kwargs.get("protocol", kwargs.get("proto", "ws"))),
                exchange=str(kwargs.get("exchange", "bidirectional_stream")),
                framing=framing,
                subprotocols=tuple(kwargs.get("subprotocols", ())),
            )
            bump = getattr(self, "_bump_runtime_plan_revision", None)
            if callable(bump):
                bump()
            return handler

        return _decorator

    def mount_openapi(
        self,
        *,
        path: str = "/openapi.json",
        name: str = "__openapi__",
    ) -> Any:
        """Mount an OpenAPI JSON endpoint onto this instance."""
        return _mount_openapi(self, path=path, name=name)

    def mount_openrpc(
        self,
        *,
        path: str = "/openrpc.json",
        name: str = "openrpc_json",
        tags: list[str] | None = None,
    ) -> Any:
        """Mount an OpenRPC JSON endpoint onto this instance."""
        return _mount_openrpc(self, path=path, name=name, tags=tags)

    def openrpc(self) -> Dict[str, Any]:
        """Build and return the OpenRPC document for this app."""
        return _build_openrpc_spec(self)

    def openapi(self) -> Dict[str, Any]:
        """Build and return the OpenAPI document for this app."""
        cached = getattr(self, "openapi_schema", None)
        if isinstance(cached, dict):
            return cached
        document = _build_openapi(self)
        self.openapi_schema = document
        return document

    def mount_zdoc(
        self, *, path: str = "/zdoc", name: str = "__zdoc__",
        spec_path: str | None = None, openapi_path: str | None = None,
        asyncapi_path: str | None = None, unwrap_rpc_params: bool = True,
    ) -> Any:
        return _mount_zdoc(self, path=path, name=name, spec_path=spec_path,
                           openapi_path=openapi_path, asyncapi_path=asyncapi_path,
                           unwrap_rpc_params=unwrap_rpc_params)

    def mount_lens(
        self,
        *,
        path: str = "/lens",
        name: str = "__lens__",
        spec_path: str | None = None,
    ) -> Any:
        """Mount ZDoc at the legacy Lens path."""
        warn("mount_lens is deprecated. Use mount_zdoc instead.", DeprecationWarning, stacklevel=2)
        return self.mount_zdoc(path=path, name=name, spec_path=spec_path)

    def mount_healthz_uix(
        self,
        *,
        path: str = "/healthz",
        name: str = "__healthz_uix__",
        healthz_path: str | None = None,
    ) -> Any:
        """Mount a human-viewable health page onto this instance."""
        if healthz_path is None:
            healthz_path = f"{self.system_prefix}/healthz"
        return _mount_healthz_uix(
            self,
            path=path,
            name=name,
            healthz_path=healthz_path,
        )

    def attach_diagnostics(
        self, *, prefix: str | None = None, app: Any | None = None
    ) -> Any:
        """Mount diagnostics router onto this app or the provided ``app``."""
        px = prefix if prefix is not None else self.system_prefix
        prov = _resolver.resolve_provider(router=self)
        get_db = prov.get_db if prov else None
        runtime = getattr(self, "runtime", None)
        kernel = getattr(runtime, "kernel", None)
        router = _mount_diagnostics(self, get_db=get_db, kernel=kernel)
        include_self = getattr(self, "include_router", None)
        if callable(include_self):
            include_self(router, prefix=px)
        if app is not None and app is not self:
            include_other = getattr(app, "include_router", None)
            if callable(include_other):
                include_other(router, prefix=px)
        invalidate = getattr(kernel, "invalidate_kernelz_payload", None)
        if callable(invalidate):
            invalidate(self)
            if app is not None and app is not self:
                invalidate(app)
        if app is None:
            self._base_routes = list(self.routes)
        return router

    # ------------------------- registry passthroughs -------------------------

    def registry(self, table: type):
        """Return the per-table OpspecRegistry."""
        return get_registry(table)

    def bind(self, table: type) -> Tuple[OpSpec, ...]:
        """Bind/rebuild a table in place (without mounting)."""
        self._merge_router_hooks_into_table(table, self._router_hooks_map)
        return _bind(table)

    def rebind(
        self, table: type, *, changed_keys: Optional[set[tuple[str, str]]] = None
    ) -> Tuple[OpSpec, ...]:
        """Targeted rebuild of a bound table."""
        return _rebind(table, changed_keys=changed_keys)

    # ------------------------- legacy helpers -------------------------

    def transactional(self, *dargs, **dkw):
        """
        Legacy-friendly decorator: @router.transactional(...)
        Wraps a function as a v3 custom op with START_TX/TX_COMMIT.
        """
        if _txn_decorator is None:
            raise RuntimeError("transactional decorator not available")
        return _txn_decorator(self, *dargs, **dkw)

    def _tigrbl_security_dependencies(self, model: type, spec: OpSpec) -> tuple[Any, ...]:
        declared = tuple(
            dep for dep in spec.secdeps
            if not getattr(dep, "__tigrbl_authenticator__", False)
            and not getattr(dep, "__tigrbl_authorizer__", None)
        )
        if model is self.tables.get(ROUTE_OPS_MODEL_NAME):
            return tuple(spec.secdeps)

        allow_attr = getattr(model, TIGRBL_ALLOW_ANON_ATTR, ())
        exemptions = (allow_attr() if callable(allow_attr) else allow_attr) or ()
        security = getattr(spec, "security", None)
        if (spec.alias in exemptions or spec.target in exemptions) and (
            security is None or security.access != "protected"
        ):
            return declared

        owners = (self, *self._mounted_security_routers.get(model, ()))
        authn = None
        authorize = []
        for owner in owners:
            for dep in _security_dependencies(owner):
                if getattr(dep, "__tigrbl_authenticator__", False):
                    if authn is None:
                        authn = dep
                    elif _authentication_dependency(owner) != authn.__wrapped__:
                        raise ValueError("Mounted router authentication conflicts with the app")
                    elif getattr(dep, "__tigrbl_require_auth__", False):
                        authn = dep
                elif all(dep.__tigrbl_authorizer__ != item.__tigrbl_authorizer__ for item in authorize):
                    authorize.append(dep)
        return (*((authn,) if authn is not None else ()), *authorize, *declared)

    def operation_security_catalog(self) -> tuple[dict[str, Any], ...]:
        """Export classified operations and the selectors in the kernel plan."""
        plan = self.runtime.kernel.kernel_plan(self)
        selectors: dict[int, list[dict[str, str]]] = {}
        for key, index in sorted(
            plan.opkey_to_meta.items(), key=lambda item: (item[0].proto, item[0].selector)
        ):
            selectors.setdefault(index, []).append({"protocol": key.proto, "selector": key.selector})
        return tuple(sorted(
            (
                {
                    "action_id": meta.security.action_id,
                    "resource_type": meta.security.resource_type,
                    "access": meta.security.access,
                    "bindings": selectors.get(index, []),
                }
                for index, meta in enumerate(plan.opmeta)
                if meta.security is not None
            ),
            key=lambda entry: entry["action_id"],
        ))

    def set_auth(
        self,
        *,
        authn: Any = None,
        allow_anon: Optional[bool] = None,
        authorize: Any = None,
        optional_authn_dep: Any = None,
    ) -> None:
        """Configure compiled security dependencies for the app.

        For a protected operation, ``authorize`` must explicitly return True.
        The callback may declare a keyword-only ``ctx`` for operation context.
        """
        if authn is not None:
            self._authn = authn
            if allow_anon is None:
                allow_anon = False
        if allow_anon is not None:
            self._allow_anon = bool(allow_anon)
        if authorize is not None:
            self._authorize = authorize
        if optional_authn_dep is not None:
            self._optional_authn_dep = optional_authn_dep

        if self._default_router is not None:
            self._default_router.set_auth(
                authn=self._authn,
                allow_anon=self._allow_anon,
                authorize=self._authorize,
                optional_authn_dep=self._optional_authn_dep,
            )
            self._sync_default_router_namespaces()

        self._bump_runtime_plan_revision()

    def _refresh_security(self) -> None:
        """Re-seed auth deps on tables and rebuild routers."""
        # Reset router to baseline and allow_anon ops cache
        self.routes = list(getattr(self, "_base_routes", self.routes))
        self._allow_anon_ops = set()
        default_router = self._ensure_default_router()
        for table in self._table_registry.values():
            default_router.include_table(table, mount_router=False)
            router = getattr(getattr(table, "rest", SimpleNamespace()), "router", None)
            if router is None:
                continue
            self.include_router(router, prefix=_default_prefix(table))
        self._sync_default_router_namespaces()

    def _collect_tables(self):
        # dedupe; handle multiple DeclarativeBases (multiple metadatas)
        seen = set()
        tables = []
        for m in self._table_registry.values():
            t = getattr(m, "__table__", None)
            if t is not None and not t.columns:
                continue
            if t is not None and t not in seen:
                seen.add(t)
                tables.append(t)
        return tables

    # ------------------------- repr -------------------------

    def __repr__(self) -> str:  # pragma: no cover
        return f"<TigrblApp tables={list(self._table_registry)} rpc={list(getattr(self.rpc, '__dict__', {}).keys())}>"
