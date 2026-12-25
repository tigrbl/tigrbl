# tigrbl/_concrete/_engine.py
from __future__ import annotations

from contextlib import contextmanager, asynccontextmanager
from dataclasses import dataclass, field
import asyncio
import inspect
from typing import Any, Callable, Optional, Tuple, Union, Protocol, TYPE_CHECKING

from tigrbl_base._base._engine_base import EngineBase
from tigrbl_base._base._engine_provider_base import EngineProviderBase

try:
    from sqlalchemy.orm import Session
    from sqlalchemy.ext.asyncio import AsyncSession
except Exception:  # pragma: no cover
    Session = object  # type: ignore
    AsyncSession = object  # type: ignore


class SessionFactory(Protocol):
    def __call__(self) -> Union[Session, AsyncSession]: ...


Builder = Callable[[], Tuple[Any, SessionFactory]]  # returns (engine, sessionmaker)

if TYPE_CHECKING:  # pragma: no cover - for type checkers only
    from tigrbl_core._spec.engine_spec import EngineProviderSpec, EngineSpec


@dataclass(frozen=True)
class EngineProvider(EngineProviderBase):
    # supports() exposes engine capabilities for compatibility checks
    def supports(self) -> dict:
        try:
            return self.spec.supports()
        except Exception:
            return {"engine": self.spec.kind or "unknown"}

    """Lazily builds an engine + sessionmaker from an :class:`EngineSpec`."""

    spec: "EngineSpec"
    _engine: Any = None
    _maker: Optional[SessionFactory] = None
    get_db: Callable[..., Any] = field(init=False)

    @property
    def kind(self) -> str:
        return "async" if self.spec.async_ else "sync"

    def to_provider(self) -> "EngineProviderBase":
        return self

    def ensure(self) -> Tuple[Any, SessionFactory]:
        if self._maker is None:
            eng, mk = self._build_with_fallbacks()
            object.__setattr__(self, "_engine", eng)
            object.__setattr__(self, "_maker", mk)
        return self._engine, self._maker  # type: ignore[return-value]

    # The engine and its session factory share a lifetime and must be rebuilt
    # together. The exporter only receives bytes, never a pool or connection.
    __tgpkhot_startup__ = ("_restore_resources", ("_engine", "_maker"), "_snapshot_resources")

    def _snapshot_resources(self) -> bytes:
        if getattr(self, "_externally_supplied", False):
            raise ValueError("externally supplied engine requires its owner's startup binding")
        if not self.spec.memory or self.spec.async_:
            raise ValueError("this provider requires an explicit resource transfer contract")
        # Inspect an existing, idle single-connection pool. Acquiring a new
        # connection here could silently snapshot a different empty database.
        pool = self._engine.pool
        record = vars(pool).get("connection")
        driver = getattr(record, "driver_connection", None)
        if driver is None or getattr(record, "in_use", True) or getattr(driver, "in_transaction", True):
            raise ValueError("snapshot requires an idle, initialized single connection")
        if not callable(getattr(driver, "serialize", None)) or not callable(getattr(driver, "deserialize", None)):
            raise ValueError("driver has no reversible snapshot capability")
        return driver.serialize()

    def _restore_resources(self, payload: bytes) -> None:
        engine, _ = self.ensure()
        try:
            handle = engine.raw_connection()
            try:
                handle.driver_connection.deserialize(payload)
            finally:
                handle.close()
        except BaseException:
            engine.dispose()
            object.__setattr__(self, "_engine", None)
            object.__setattr__(self, "_maker", None)
            raise

    def _build_with_fallbacks(self) -> Tuple[Any, SessionFactory]:
        from tigrbl_core._spec.engine_spec import EngineSpec
        from tigrbl_core._spec.plugins import load_engine_plugins
        from tigrbl_core._spec.registry import get_engine_registration

        if isinstance(self.spec, EngineSpec) and self.spec.kind in {"sqlite", "postgres"}:
            load_engine_plugins()
            registration = get_engine_registration(self.spec.kind)
            # Native session plugins share the core registry with ORM engines.
            use_native_session = (self.spec.mapping or {}).get("native_session") is True
            if not use_native_session and getattr(registration, "orm_compatible", True) is False:
                return self._build_standard_engine()

        try:
            return self.spec.build()
        except RuntimeError as exc:
            if "Unknown or unavailable engine kind" not in str(exc):
                raise

        # Workspace/dev runs may not expose plugin entry-point metadata.
        try:
            from tigrbl_concrete.engine.plugins import register as _register_concrete

            _register_concrete()
            return self.spec.build()
        except Exception:
            pass

        return self._build_standard_engine()

    def _build_standard_engine(self) -> Tuple[Any, SessionFactory]:
        from tigrbl_concrete.engine import builders as _builders

        if self.spec.kind == "sqlite":
            if self.spec.async_:
                return _builders.async_sqlite_engine(
                    path=self.spec.path,
                    pool=self.spec.pool,
                )
            return _builders.blocking_sqlite_engine(
                path=self.spec.path,
                pool=self.spec.pool,
            )

        if self.spec.kind == "postgres":
            if self.spec.async_:
                return _builders.async_postgres_engine(
                    dsn=getattr(self.spec, "dsn", None),
                    user=self.spec.user or "app",
                    pwd=self.spec.pwd,
                    host=self.spec.host or "localhost",
                    port=self.spec.port or 5432,
                    db=self.spec.name or "app_db",
                    pool_size=self.spec.pool_size,
                    max_size=self.spec.max,
                )
            return _builders.blocking_postgres_engine(
                dsn=getattr(self.spec, "dsn", None),
                user=self.spec.user or "app",
                pwd=self.spec.pwd,
                host=self.spec.host or "localhost",
                port=self.spec.port or 5432,
                db=self.spec.name or "app_db",
                pool_size=self.spec.pool_size,
                max_overflow=self.spec.max,
            )

        return self.spec.build()

    def session(self) -> Union[Session, AsyncSession]:
        _, mk = self.ensure()
        return mk()  # type: ignore[misc]

    def __post_init__(self) -> None:
        if self._engine is not None or self._maker is not None:
            object.__setattr__(self, "_externally_supplied", True)
        if self.spec.async_:

            async def _get_db() -> Any:
                db = self.session()
                try:
                    yield db  # type: ignore[misc]
                finally:
                    close = getattr(db, "close", None)
                    if callable(close):
                        rv = close()
                        if inspect.isawaitable(rv):
                            await rv

            object.__setattr__(self, "get_db", _get_db)
        else:

            def _get_db() -> Any:
                db = self.session()
                try:
                    yield db  # type: ignore[misc]
                finally:
                    close = getattr(db, "close", None)
                    if callable(close):
                        rv = close()
                        if inspect.isawaitable(rv):
                            try:
                                loop = asyncio.get_running_loop()
                            except RuntimeError:
                                asyncio.run(rv)
                            else:
                                loop.create_task(rv)

            object.__setattr__(self, "get_db", _get_db)


@dataclass
class Engine(EngineBase):
    # Delegate to provider/spec for capability reporting
    def supports(self) -> dict:
        try:
            return self.provider.supports()
        except Exception:
            return {"engine": self.spec.kind or "unknown"}

    """Thin façade over an :class:`EngineSpec` with convenient (a)context managers."""

    spec: "EngineSpec"
    provider: EngineProvider = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider", EngineProvider(self.spec))

    @property
    def is_async(self) -> bool:
        return self.provider.kind == "async"

    def to_provider(self) -> "EngineProviderBase":
        return self.provider

    def raw(self) -> Tuple[Any, SessionFactory]:
        return self.provider.ensure()

    async def _delegate_batch_session_method(self, name: str, *args: Any) -> Any:
        if self.is_async:
            async with self.asession() as db:
                fn = getattr(db, name, None)
                if not callable(fn):
                    raise NotImplementedError(
                        f"engine session does not implement {name}"
                    )
                rv = fn(*args)
                return await rv if inspect.isawaitable(rv) else rv

        with self.session() as db:
            fn = getattr(db, name, None)
            if not callable(fn):
                raise NotImplementedError(f"engine session does not implement {name}")
            rv = fn(*args)
            return await rv if inspect.isawaitable(rv) else rv

    async def _executeloop_impl(self, statements: Any) -> Any:
        return await self._delegate_batch_session_method("executeloop", statements)

    async def _executemany_impl(self, stmt: Any, parameter_sets: Any) -> Any:
        return await self._delegate_batch_session_method(
            "executemany", stmt, parameter_sets
        )

    @staticmethod
    def collect(
        *,
        app: Any | None = None,
        router: Any | None = None,
        tables: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        from tigrbl_core.config.engine_traversal import collect_engine_bindings

        return collect_engine_bindings(app=app, router=router, tables=tables)

    @staticmethod
    def install(collected: dict[str, Any]) -> None:
        from tigrbl_concrete._concrete import engine_resolver as _resolver

        default_db = collected.get("default")
        if default_db is not None:
            _resolver.set_default(default_db)
        for router_obj, db in (collected.get("router") or {}).items():
            _resolver.register_router(router_obj, db)
        for table_obj, db in (collected.get("tables") or {}).items():
            _resolver.register_table(table_obj, db)
        for (model, alias), db in (collected.get("ops") or {}).items():
            _resolver.register_op(model, alias, db)
        for (model, alias), name in (collected.get("op_names") or {}).items():
            _resolver.register_op_engine_name(model, alias, name)

    @staticmethod
    def install_from_objects(
        *,
        app: Any | None = None,
        router: Any | None = None,
        tables: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        collected = Engine.collect(app=app, router=router, tables=tables)
        Engine.install(collected)
        return collected

    @staticmethod
    def collect_bindings(
        *,
        app: Any | None = None,
        router: Any | None = None,
        tables: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        """Backward-compatible alias for :meth:`collect`."""
        return Engine.collect(app=app, router=router, tables=tables)

    @staticmethod
    def install_bindings(collected: dict[str, Any]) -> None:
        """Backward-compatible alias for :meth:`install`."""
        Engine.install(collected)

    @property
    def get_db(self) -> Callable[..., Any]:
        return self.provider.get_db

    @contextmanager
    def session(self) -> Session:
        db = self.provider.session()
        try:
            yield db  # type: ignore[return-value]
        finally:
            close = getattr(db, "close", None)
            if callable(close):
                close()

    @asynccontextmanager
    async def asession(self) -> AsyncSession:
        db = self.provider.session()
        try:
            yield db  # type: ignore[return-value]
        finally:
            close = getattr(db, "close", None)
            if callable(close):
                # AsyncSession.close() is sync; close() may exist as async in some impls
                res = close()
                if hasattr(res, "__await__"):
                    await res


def provider_from_spec(spec: "EngineSpec | EngineProviderSpec") -> "EngineProvider":
    """Materialize a concrete :class:`EngineProvider` from a core provider/spec value."""
    if hasattr(spec, "spec"):
        return EngineProvider(spec.spec)  # type: ignore[arg-type]
    return EngineProvider(spec)


Provider = EngineProvider
