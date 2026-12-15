from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...phases import PhaseName, _normalize_phase_name


async def _maybe_await(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


@dataclass(frozen=True, slots=True)
class DbCapabilities:
    allow_flush: bool
    allow_commit: bool
    commit_requires_owned_tx: bool
    allow_refresh: bool = False


_PHASE_DB_CAPABILITIES: dict[PhaseName, DbCapabilities] = {
    "INGRESS_BEGIN": DbCapabilities(False, False, True, False),
    "INGRESS_PARSE": DbCapabilities(False, False, True, False),
    "INGRESS_DISPATCH": DbCapabilities(False, False, True, False),
    "SECURITY": DbCapabilities(False, False, True, False),
    "DEPENDENCIES": DbCapabilities(False, False, True, False),
    "PRE_TX_BEGIN": DbCapabilities(False, False, True, False),
    "START_TX": DbCapabilities(False, False, True, False),
    "PRE_HANDLER": DbCapabilities(True, False, True, False),
    "HANDLER": DbCapabilities(True, True, True, False),
    "POST_HANDLER": DbCapabilities(True, False, True, False),
    "PRE_COMMIT": DbCapabilities(False, False, True, False),
    "TX_COMMIT": DbCapabilities(True, True, True, False),
    "POST_COMMIT": DbCapabilities(True, False, True, True),
    "POST_RESPONSE": DbCapabilities(False, False, True, False),
    "EGRESS_SHAPE": DbCapabilities(False, False, True, False),
    "EGRESS_FINALIZE": DbCapabilities(False, False, True, False),
    "ON_ERROR": DbCapabilities(False, False, True, False),
    "ON_PRE_TX_BEGIN_ERROR": DbCapabilities(False, False, True, False),
    "ON_START_TX_ERROR": DbCapabilities(False, False, True, False),
    "ON_PRE_HANDLER_ERROR": DbCapabilities(False, False, True, False),
    "ON_HANDLER_ERROR": DbCapabilities(False, False, True, False),
    "ON_POST_HANDLER_ERROR": DbCapabilities(False, False, True, False),
    "ON_PRE_COMMIT_ERROR": DbCapabilities(False, False, True, False),
    "ON_TX_COMMIT_ERROR": DbCapabilities(False, False, True, False),
    "ON_POST_COMMIT_ERROR": DbCapabilities(False, False, True, False),
    "ON_POST_RESPONSE_ERROR": DbCapabilities(False, False, True, False),
    "TX_ROLLBACK": DbCapabilities(False, False, True, False),
}


def phase_db_capabilities(phase: str) -> DbCapabilities:
    phase = _normalize_phase_name(phase)
    try:
        return _PHASE_DB_CAPABILITIES[phase]  # type: ignore[index]
    except KeyError as exc:  # pragma: no cover
        raise RuntimeError(f"Unknown phase for PhaseDb binding: {phase!r}") from exc


class PhaseDb:
    __slots__ = ("_db", "_phase", "_caps", "_owns_tx")

    def __init__(
        self,
        db: Any,
        *,
        phase: str,
        caps: DbCapabilities,
        owns_tx: bool,
    ) -> None:
        self._db = db
        self._phase = phase
        self._caps = caps
        self._owns_tx = owns_tx

    @property
    def raw(self) -> Any:
        return self._db

    def _deny(self, op: str) -> RuntimeError:
        return RuntimeError(f"db.{op}() is not allowed during {self._phase} phase")

    async def flush(self) -> None:
        if not self._caps.allow_flush:
            raise self._deny("flush")
        await _maybe_await(self._db.flush())

    async def commit(self) -> None:
        if not self._caps.allow_commit:
            raise self._deny("commit")
        if self._caps.commit_requires_owned_tx and not self._owns_tx:
            raise self._deny("commit")
        await _maybe_await(self._db.commit())

    async def refresh(self, instance: Any) -> None:
        if not self._caps.allow_refresh:
            raise self._deny("refresh")
        await _maybe_await(self._db.refresh(instance))

    async def rollback(self) -> None:
        await _maybe_await(self._db.rollback())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)


def enter_compiled_phase(ctx: Any, phase: str, caps: DbCapabilities) -> None:
    """Use linked permissions with the current invocation's session and ownership."""
    # A hook may install a session between any two linked phases.
    if getattr(type(ctx), "_db_in_bag", False):
        object.__setattr__(ctx, "phase", phase)
        state = ctx.bag
    else:
        ctx.phase = phase
        state = getattr(ctx, "bag", None)
        if not isinstance(state, dict) or "_raw_db" not in state:
            state = ctx
    raw = state.get("_raw_db")
    if raw is not None:
        ctx.db = PhaseDb(
            raw, phase=phase, caps=caps, owns_tx=bool(state.get("owns_tx"))
        )
    elif isinstance(state.get("db"), PhaseDb):
        ctx.db = None


def bind_phase_db(ctx: Any) -> Any:
    raw_db = getattr(ctx, "_raw_db", None)
    if raw_db is None:
        ctx.db = None
        return ctx

    phase = getattr(ctx, "phase", None)
    if not isinstance(phase, str) or not phase:
        raise RuntimeError("ctx.phase must be set before PhaseDb binding")

    owns_tx = bool(getattr(ctx, "owns_tx", False))
    temp = getattr(ctx, "temp", None)
    cache_token = (id(raw_db), owns_tx)
    cache: dict[str, PhaseDb] | None = None
    if isinstance(temp, dict):
        cached_token = temp.get("_phase_db_cache_token")
        if cached_token == cache_token:
            maybe_cache = temp.get("_phase_db_cache")
            if isinstance(maybe_cache, dict):
                cache = maybe_cache
        else:
            temp["_phase_db_cache_token"] = cache_token
            temp["_phase_db_cache"] = {}
            cache = temp["_phase_db_cache"]

    if cache is not None:
        wrapped = cache.get(phase)
        if wrapped is None:
            wrapped = PhaseDb(
                raw_db,
                phase=phase,
                caps=phase_db_capabilities(phase),
                owns_tx=owns_tx,
            )
            cache[phase] = wrapped
        ctx.db = wrapped
        return ctx

    ctx.db = PhaseDb(
        raw_db,
        phase=phase,
        caps=phase_db_capabilities(phase),
        owns_tx=owns_tx,
    )
    return ctx


def phase_binder(phase: str):
    """Bind policy once while keeping session selection local to each entry."""
    caps = phase_db_capabilities(phase)

    def bind(ctx):
        raw = getattr(ctx, "_raw_db", None)
        ctx.db = None if raw is None else PhaseDb(
            raw, phase=phase, caps=caps, owns_tx=bool(getattr(ctx, "owns_tx", False))
        )
        return ctx

    return bind


def run(ctx: Any) -> Any:
    return bind_phase_db(ctx)


run.__tigrbl_bind_phase__ = phase_binder


__all__ = ["DbCapabilities", "PhaseDb", "bind_phase_db", "phase_db_capabilities", "run"]


def bind_optional_transaction(step, *, begin):
    """Keep phase effects for unscoped operations with no transaction backend."""

    async def optional(ctx):
        db = ctx.get("db")
        raw = db.raw if type(db) is PhaseDb else db
        temp = ctx.temp
        if ((db is None and ctx.get("session") is None) or type(raw) is dict) and (
            not temp.get("batch_resident_admitted")
            and not temp.get("batch_resident_handled")
            and "__sys_db_release__" not in temp
        ):
            temp["__sys_tx_open__"] = False
            if begin and db is not None:
                temp["__sys_tx_joined__"] = False
            return
        await step(None, ctx)

    return optional
