# pkgs/standards/tigrbl_core/tigrbl/_spec/engine_spec.py
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from inspect import signature
from typing import Optional, Mapping, Union, Any, Tuple
from urllib.parse import urlsplit, urlunsplit

from .migration_capabilities import MigrationCapabilities
from .engine_op_capabilities import EngineOpBinding
from .serde import SerdeMixin

SessionFactory = Any


@dataclass(frozen=True)
class EngineCapabilities(SerdeMixin):
    engine: str
    transactional: bool
    async_native: bool
    isolation_levels: tuple[str, ...]
    read_only_enforced: bool

    @classmethod
    def from_storage(cls, storage: Mapping[str, Any], kind: str) -> "EngineCapabilities":
        if not isinstance(storage, Mapping):
            raise TypeError("Expected an engine storage capability mapping")
        flags = tuple(
            storage.get(key, False)
            for key in ("transactional", "async_native", "read_only_enforced")
        )
        levels = storage.get("isolation_levels", ())
        if (
            any(type(flag) is not bool for flag in flags)
            or not isinstance(levels, (tuple, list, set, frozenset))
            or any(not isinstance(level, str) for level in levels)
        ):
            raise TypeError("Invalid engine storage capabilities")
        return cls(kind, flags[0], flags[1], tuple(sorted(set(levels))), flags[2])


@dataclass(frozen=True)
class EngineProviderSpec(SerdeMixin):
    """Concrete-agnostic wrapper for provider-like engine bindings."""

    spec: "EngineSpec"

    @staticmethod
    def from_any(x: Any | None) -> Optional["EngineProviderSpec"]:
        if x is None:
            return None
        if isinstance(x, EngineProviderSpec):
            return x
        spec = getattr(x, "spec", None)
        if isinstance(spec, EngineSpec):
            return EngineProviderSpec(spec=spec)
        spec = EngineSpec.from_any(x)
        if spec is None:
            return None
        return EngineProviderSpec(spec=spec)


# The value stored by @engine_ctx on App/API/Table/Op.
EngineCfg = Union[
    str,
    Mapping[str, object],
    "EngineSpec",
    EngineProviderSpec,
    object,
]


@dataclass
class EngineSpec(SerdeMixin):
    """
    Canonical, normalized engine spec → Provider factory.

    Input comes from @engine_ctx attached to an App/API/Table/Op:
      • DSN string:
          "sqlite://:memory:" ,
          "sqlite:///./file.db" ,
          "sqlite+aiosqlite:///./file.db" ,
          "postgresql://user:pwd@host:5432/db" ,
          "postgresql+asyncpg://user:pwd@host:5432/db"
          "analytics.duckdb" ,
          "quack://analytics.internal:9494"
      • Mapping (recommended for clarity/portability):
          {"kind":"sqlite","async":True,"path":"./file.db"}
          {"kind":"postgres","async":True,"host":"db","db":"app_db",...}
          {<external kind> ...}  # for plugin engines
    """

    # normalized
    kind: Optional[str] = None  # "sqlite" | "postgres" | <external>
    async_: bool = False

    # canonical DSN (optional) and raw mapping (for external engines)
    dsn: Optional[str] = None
    mapping: Optional[Mapping[str, object]] = None

    # sqlite
    path: Optional[str] = None  # file path (None → memory)
    memory: bool = False
    pool: Optional[str] = None

    # postgres
    user: Optional[str] = None
    pwd: Optional[str] = field(default=None, repr=False)
    host: Optional[str] = None
    port: Optional[int] = None
    name: Optional[str] = None
    pool_size: int = 10
    max: int = 20  # max_overflow (sync) or max_size (async)

    # ---------- parsing ----------

    @staticmethod
    def from_any(x: EngineCfg | None) -> Optional["EngineSpec"]:
        """Parse DSN/Mapping/Provider/Engine into an :class:`EngineSpec`."""
        if x is None:
            return None

        if isinstance(x, EngineSpec):
            return x

        spec = getattr(x, "spec", None)
        if isinstance(spec, EngineSpec):
            return spec
        if spec is not None:
            # Accept EngineSpec-like instances coming from alternate import
            # paths (for example ``tigrbl._spec.engine_spec.EngineSpec`` vs
            # ``tigrbl_core._spec.engine_spec.EngineSpec``).
            if hasattr(spec, "kind") and hasattr(spec, "async_"):
                return EngineSpec.from_any(
                    {
                        "kind": getattr(spec, "kind", None),
                        "async": getattr(spec, "async_", False),
                        "dsn": getattr(spec, "dsn", None),
                        "path": getattr(spec, "path", None),
                        "memory": getattr(spec, "memory", False),
                        "pool": getattr(spec, "pool", None),
                        "user": getattr(spec, "user", None),
                        "pwd": getattr(spec, "pwd", None),
                        "host": getattr(spec, "host", None),
                        "port": getattr(spec, "port", None),
                        "name": getattr(spec, "name", None),
                        "pool_size": getattr(spec, "pool_size", 10),
                        "max": getattr(spec, "max", 20),
                    }
                )

        # DSN string
        if isinstance(x, str):
            s = x.strip()
            # sqlite async
            if s.startswith("sqlite+aiosqlite://") or s.startswith("sqlite+aiosqlite:"):
                path = urlsplit(s).path or ""
                if s.startswith("sqlite+aiosqlite:////"):
                    if path.startswith("//"):
                        path = path[1:]
                    path = path or None
                else:
                    path = path.lstrip("/") or None
                mem = path in {None, ":memory:", "/:memory:"} or s.endswith(":memory:")
                return EngineSpec(
                    kind="sqlite", async_=True, path=path, memory=mem, dsn=s
                )
            # sqlite sync
            if s.startswith("sqlite://") or s.startswith("sqlite:"):
                # handle sqlite://:memory: and sqlite:///file.db
                if s.startswith("sqlite://:memory:") or s.endswith(":memory:"):
                    return EngineSpec(
                        kind="sqlite", async_=False, path=None, memory=True, dsn=s
                    )
                # Take the path part after scheme; urlsplit handles both sqlite:// and sqlite:/// forms
                p = urlsplit(s).path or ""
                if s.startswith("sqlite:////"):
                    if p.startswith("//"):
                        p = p[1:]
                    p = p or None
                else:
                    p = p.lstrip("/") or None
                mem = p is None
                return EngineSpec(
                    kind="sqlite", async_=False, path=p, memory=mem, dsn=s
                )

            # postgres async
            if s.startswith("postgresql+asyncpg://") or s.startswith(
                "postgres+asyncpg://"
            ):
                return EngineSpec(kind="postgres", async_=True, dsn=s)
            # postgres sync
            if s.startswith((
                "postgresql://", "postgres://", "postgresql+psycopg://", "postgresql+psycopg2://"
            )):
                return EngineSpec(kind="postgres", async_=False, dsn=s)

            # DuckDB accepts its quack URI as well as a direct database file.
            if s.lower().startswith("quack:") or s.lower().endswith(".duckdb"):
                return EngineSpec(kind="duckdb", async_=False, dsn=s)

            raise ValueError(f"Unsupported DSN: {s}")

        # Mapping
        if not isinstance(x, Mapping):
            raise ValueError(
                "Engine config must be a DSN string, mapping, or EngineSpec-like object"
            )

        m = x

        # Helpers
        def _get_bool(key: str, *aliases: str, default: bool = False) -> bool:
            for k in (key, *aliases):
                if k in m:
                    return bool(m[k])  # type: ignore[index]
            return default

        def _get_str(
            key: str, *aliases: str, default: Optional[str] = None
        ) -> Optional[str]:
            for k in (key, *aliases):
                if k in m and m[k] is not None:
                    return str(m[k])  # type: ignore[index]
            return default

        def _get_int(
            key: str, *aliases: str, default: Optional[int] = None
        ) -> Optional[int]:
            for k in (key, *aliases):
                if k in m and m[k] is not None:
                    try:
                        return int(m[k])  # type: ignore[index]
                    except Exception:
                        return default
            return default

        k = str(m.get("kind", m.get("engine", ""))).lower()  # type: ignore[index]
        if k == "sqlite":
            async_ = _get_bool("async", "async_", default=False)
            path = _get_str("path")
            memory = (
                _get_bool("memory", default=False)
                or (str(m.get("mode", "")).lower() == "memory")
                or (path is None)
            )
            return EngineSpec(
                kind="sqlite",
                async_=async_,
                path=path,
                memory=memory,
                pool=_get_str("pool"),
                dsn=_get_str("dsn", "url"),
                mapping=m,
            )

        if k == "postgres":
            async_ = _get_bool("async", "async_", default=False)
            return EngineSpec(
                kind="postgres",
                async_=async_,
                user=_get_str("user"),
                pwd=_get_str("pwd", "password"),
                host=_get_str("host"),
                port=_get_int("port"),
                name=_get_str("db", "name"),
                pool_size=_get_int("pool_size", default=10) or 10,
                max=_get_int("max", "max_overflow", "max_size", default=20) or 20,
                dsn=_get_str("dsn", "url"),
                mapping=m,
            )

        # External / unknown kinds – keep mapping and defer to registry at build()
        return EngineSpec(
            kind=k or None,
            async_=_get_bool("async", "async_", default=False),
            dsn=_get_str("dsn", "url"),
            mapping=m,
        )

    # ---------- realization ----------

    def to_provider(self) -> Any:
        """Return a concrete-agnostic provider wrapper.

        ``tigrbl_core`` must remain independent from ``tigrbl_concrete``.
        Concrete and base runtimes can override this contract to provide
        framework/runtime-specific provider implementations.
        """
        return EngineProviderSpec(spec=self)

    def build(self) -> Tuple[Any, SessionFactory]:
        """Construct the engine/sessionmaker via registered providers.

        Core does not ship concrete engine implementations.
        """

        # External/registered engines (including sqlite/postgres when provided
        # by concrete runtime extensions).
        try:
            from .plugins import load_engine_plugins
            from .registry import get_engine_registration, known_engine_kinds

            load_engine_plugins()
            reg = get_engine_registration(self.kind or "")
        except Exception:
            reg = None
        if reg:
            mapping = self.mapping or {}
            return reg.build(mapping=mapping, spec=self, dsn=self.dsn)

        # No registration found: helpful error
        try:
            from .registry import known_engine_kinds  # re-import defensive

            kinds = ", ".join(known_engine_kinds()) or "(none)"
        except Exception:
            kinds = "(unknown)"
        raise RuntimeError(
            f"Unknown or unavailable engine kind '{self.kind}'. Installed engine kinds: {kinds}. "
            f"If this is an optional extension, install its package (e.g., 'pip install tigrbl_engine_{self.kind}')."
        )

    def supports(self) -> dict[str, Any]:
        from .plugins import load_engine_plugins
        from .registry import get_engine_registration

        storage = self._storage_capabilities()
        load_engine_plugins()
        registration = get_engine_registration(self.kind or "")
        advertise = getattr(registration, "migration_capabilities", None)
        migrations = advertise(spec=self) if advertise is not None else MigrationCapabilities()
        return {**storage, "migrations": asdict(migrations)}

    def capabilities(self) -> EngineCapabilities:
        """Inspect typed storage guarantees without constructing an engine."""
        registration = self._capability_registration()
        advertise = getattr(registration, "capabilities", None)
        if advertise is None:
            storage = {"async_native": self.async_}
        else:
            try:
                signature(advertise).bind(spec=self, mapping=self.mapping)
            except TypeError:
                storage = advertise()
            else:
                storage = advertise(spec=self, mapping=self.mapping)
        return EngineCapabilities.from_storage(storage, self.kind or "unknown")

    def operation_bindings(self, *, table: str) -> tuple[EngineOpBinding, ...]:
        """Resolve operations and handlers together for a configured table."""
        registration = self._capability_registration()
        bind = getattr(registration, "operation_bindings", None)
        if bind is None:
            return ()
        bindings = tuple(bind(spec=self, table=table))
        if any(not isinstance(binding, EngineOpBinding) for binding in bindings):
            raise TypeError("Invalid provider operation binding")
        return bindings

    def _capability_registration(self):
        from .plugins import load_engine_plugins
        from .registry import get_engine_registration

        load_engine_plugins()
        return get_engine_registration(self.kind or "")

    def migration_provider(self):
        from .plugins import load_engine_plugins
        from .registry import get_engine_registration

        load_engine_plugins()
        registration = get_engine_registration(self.kind or "")
        factory = getattr(registration, "migration_provider", None)
        if factory is None:
            raise ValueError(f"engine {self.kind!r} has no migration provider")
        return factory(spec=self)

    def _storage_capabilities(self) -> dict[str, Any]:
        """Return capability dictionary for this engine spec.
        For external kinds, consult the plugin registry if available.
        """
        # Built-ins
        if self.kind == "sqlite":
            try:
                from .capabilities import sqlite_capabilities

                return sqlite_capabilities(async_=self.async_, memory=self.memory)
            except Exception:
                pass
        if self.kind == "postgres":
            try:
                from .capabilities import postgres_capabilities

                return postgres_capabilities(async_=self.async_)
            except Exception:
                pass
        # External/registered engines
        try:
            from .plugins import load_engine_plugins
            from .registry import get_engine_registration

            load_engine_plugins()
            reg = get_engine_registration(self.kind or "")
        except Exception:
            reg = None
        if reg and getattr(reg, "capabilities", None):
            try:
                # Try flexible signature: capabilities(spec=..., mapping=...)
                return reg.capabilities(spec=self, mapping=self.mapping)
            except TypeError:
                try:
                    return reg.capabilities()
                except Exception:
                    pass
            except Exception:
                pass
        # Fallback minimal shape
        return {
            "transactional": False,
            "async_native": bool(self.async_),
            "isolation_levels": set(),
            "read_only_enforced": False,
            "engine": self.kind or "unknown",
        }

    def __repr__(self) -> str:  # pragma: no cover - deterministic output
        def _redact_dsn(dsn: Optional[str]) -> Optional[str]:
            if not dsn:
                return dsn
            try:
                parts = urlsplit(dsn)
            except Exception:
                return dsn
            if not parts.scheme or parts.password is None:
                return dsn
            user = parts.username or ""
            userinfo = f"{user}:***" if user else "***"
            host = parts.hostname or ""
            netloc = f"{userinfo}@{host}" if host else userinfo
            if parts.port is not None:
                netloc = f"{netloc}:{parts.port}"
            return urlunsplit(
                (parts.scheme, netloc, parts.path, parts.query, parts.fragment)
            )

        def _redact_mapping(
            mapping: Optional[Mapping[str, object]],
        ) -> Optional[dict[str, object]]:
            if mapping is None:
                return None
            redacted: dict[str, object] = {}
            for key, value in mapping.items():
                if str(key).lower() in {
                    "pwd",
                    "password",
                    "pass",
                    "secret",
                    "token",
                }:
                    redacted[key] = "***"
                else:
                    redacted[key] = value
            return redacted

        fields = [
            ("kind", self.kind),
            ("async_", self.async_),
            ("dsn", _redact_dsn(self.dsn)),
            ("mapping", _redact_mapping(self.mapping)),
            ("path", self.path),
            ("memory", self.memory),
            ("pool", self.pool),
            ("user", self.user),
            ("host", self.host),
            ("port", self.port),
            ("name", self.name),
            ("pool_size", self.pool_size),
            ("max", self.max),
        ]
        return "EngineSpec(" + ", ".join(f"{k}={v!r}" for k, v in fields) + ")"
