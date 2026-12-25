from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from collections.abc import Mapping, MutableMapping
from typing import Any, Optional, Union

from tigrbl_atoms.atoms.sys._db import _in_transaction
from tigrbl_atoms.types import build_error_ctx, error_phase_for, select_error_edge
from tigrbl_kernel.helpers import _g, _run_chain
from tigrbl_kernel.packed_access import (
    OPERATION_PHASES,
    TRANSACTION_PHASES,
    TRANSIENT_PHASES,
)
from tigrbl_typing.gw import GwRawEnvelope
from tigrbl_typing.status import create_standardized_error
from tigrbl_atoms.atoms.ingress.envelopes import (
    prepare_error_builders,
    has_error_response,
)

from ..config.constants import CTX_SKIP_PERSIST_FLAG
from ._invoke_support import (
    _default_status_for_alias as _default_status_for_alias,
    _maybe_await as _maybe_await,
    _normalize_result_payload as _normalize_result_payload,
    _reduce_log_noise as _reduce_log_noise,
    _rollback_if_owned as _rollback_if_owned,
    _unwrap_ctx_result as _unwrap_ctx_result,
    logger as logger,
)
from .ctx.response_state import _ResponseState
from .types import AsyncSession, PhaseChains, Request, Session, _Ctx


@dataclass(slots=True)
class DecodedInvocation:
    owns_tx: bool
    skip_persist: bool
    skip_post_commit: bool
    phase: str | None = None


def _final_result(value):
    """Return an independent wire value after POST_COMMIT can mutate the result."""
    if type(value) is _Ctx._plain_result_type:
        if "status_code" in value and "body" in value:
            return value
        # The bound response already normalized plain fields. Recheck live
        # keys and values because hooks may have changed them in place.
        for key, item in value.items():
            if type(key) is not str or (
                item is not None and type(item) not in (str, int, float, bool, bytes, bytearray)
            ):
                break
        else:
            return value.copy()
    return _normalize_result_payload(_unwrap_ctx_result(value))


def _normalize_response(ctx):
    bag = ctx.bag
    current_result = bag.get("result")
    if current_result is None:
        fallback = (
            ctx.get("obj")
            or ctx.get("objs")
            or (
                ctx.get("temp", {}).get("egress", {}).get("result")
                if isinstance(ctx.get("temp"), Mapping)
                else None
            )
        )
        if fallback is not None:
            ctx["result"] = fallback
        current_result = bag.get("result")

    temp = ctx.temp
    serializer = bag.get("response_serializer")
    response_state = bag.get("response")
    if current_result is None and response_state is not None:
        current_result = getattr(response_state, "result", None)
    if current_result is None:
        current_result = getattr(ctx, "obj", None)

    if type(current_result) not in (dict, _Ctx._plain_result_type):
        current_result = _unwrap_ctx_result(current_result)

    published = False
    if has_error_response(ctx):
        ctx["result"] = None
    elif callable(serializer):
        try:
            ctx["result"] = serializer(current_result)
        except Exception:
            logger.exception("response serialization failed", exc_info=True)
    elif type(response_state) is _ResponseState and response_state._ctx is ctx:
        # Publishing through the bound response also writes the bag.
        response_state.result = _normalize_result_payload(current_result)
        published = True
    else:
        ctx["result"] = _normalize_result_payload(current_result)

    if bag.get("status_code") is None:
        ctx.status_code = _default_status_for_alias(bag.get("op"), bag.get("target"))

    if published:
        return temp
    response_obj = bag.get("response")
    if response_obj is None:
        ctx.response = SimpleNamespace(result=ctx.get("result"))
    else:
        setattr(response_obj, "result", ctx.get("result"))

    return temp


async def _invoke(
    *,
    request: Optional[Request],
    db: Union[Session, AsyncSession, None],
    phases: Optional[PhaseChains],
    ctx: Optional[MutableMapping[str, Any]] = None,
    defer_response=None,
    linked=None,
    _owned_seed=False,
) -> Any:
    """Execute an operation through explicit phases with strict write policies."""

    _reduce_log_noise()

    ctx = _Ctx.ensure(request=request, db=db, seed=ctx, _owned_seed=_owned_seed)
    if getattr(ctx, "app", None) is None and getattr(ctx, "router", None) is not None:
        ctx.app = ctx.router
    if getattr(ctx, "op", None) is None and getattr(ctx, "method", None) is not None:
        ctx.op = ctx.method
    env = ctx.get("env")
    op_name = getattr(ctx, "op", None) or getattr(ctx, "method", None)
    if env is None or type(env) is GwRawEnvelope:
        ctx["env"] = SimpleNamespace(method=op_name)
    elif getattr(env, "method", None) in (None, "", "unknown"):
        try:
            setattr(env, "method", op_name)
        except Exception:
            ctx["env"] = SimpleNamespace(method=op_name)
    if getattr(ctx, "model", None) is None:
        obj = getattr(ctx, "obj", None)
        if obj is not None:
            ctx.model = type(obj)
    skip_persist: bool = bool(ctx.get(CTX_SKIP_PERSIST_FLAG) or ctx.get("skip_persist"))
    skip_ingress: bool = bool(ctx.get("skip_ingress"))
    skip_egress: bool = bool(ctx.get("skip_egress"))
    skip_post_commit: bool = bool(ctx.get("skip_post_commit"))
    prepare_error_builders(ctx)

    existed_tx_before = _in_transaction(db) if db is not None else False

    async def _run_phase(name: str, *, nonfatal: bool = False) -> None:
        chain = _g(phases, name)
        if not chain:
            return

        owns_tx_now = not existed_tx_before
        in_tx = not skip_persist and name in TRANSACTION_PHASES
        ctx.phase = name
        ctx.owns_tx = owns_tx_now

        try:
            if linked is None:
                await _run_chain(ctx, chain, phase=name)
            else:
                await linked(ctx, phase=name)
        except Exception as exc:
            await _fail(name, exc, in_tx, owns_tx_now, nonfatal)

    async def _fail(name, exc, in_tx, owns_tx_now, nonfatal):
        edge = select_error_edge(
            name,
            rollback_required=bool(in_tx and owns_tx_now),
        )
        build_error_ctx(
            ctx,
            exc,
            failed_phase=name,
            err_target=edge.target,
            rollback_required=edge.target.kind == "rollback",
        )
        if in_tx:
            await _rollback_if_owned(db, owns_tx_now, phases=phases, ctx=ctx)
        err_name = error_phase_for(name)
        try:
            await _run_chain(
                ctx, _g(phases, err_name) or _g(phases, "ON_ERROR"), phase=err_name
            )
        except Exception:  # pragma: no cover
            pass
        if nonfatal:
            logger.exception("%s failed (nonfatal): %s", name, exc)
            return
        raise create_standardized_error(exc)

    if not skip_ingress:
        for phase in ("INGRESS_BEGIN", "INGRESS_PARSE", "INGRESS_ROUTE"):
            await _run_phase(phase)
    decoded = None
    if linked is not None and skip_ingress and skip_egress:
        decoded = getattr(getattr(linked, "runner", linked), "run_decoded", None)
    if decoded is not None:
        invocation = DecodedInvocation(
            not existed_tx_before, skip_persist, skip_post_commit
        )
        try:
            temp = await decoded(ctx, phases, invocation)
        except Exception as exc:
            name = invocation.phase
            if name is None:  # normalization is outside the phase error boundary
                raise
            in_tx = not skip_persist and name in TRANSACTION_PHASES
            await _fail(name, exc, in_tx, invocation.owns_tx, False)
    else:
        for phase in TRANSIENT_PHASES if skip_persist else OPERATION_PHASES:
            await _run_phase(phase)
        temp = _normalize_response(ctx)
        if not skip_post_commit:
            await _run_phase("POST_COMMIT")

    async def complete_response():
        await _run_phase("POST_RESPONSE", nonfatal=True)

    if skip_egress and defer_response is not None:
        defer_response(complete_response, ctx)
    if not skip_egress:
        await _run_phase("EGRESS_SHAPE")
        await _run_phase("EGRESS_FINALIZE")
        await complete_response()
    result = ctx.get("result")
    if result is not None:
        response = ctx.response
        if response is not None and not (
            type(response) is _ResponseState
            and response._ctx is ctx
            and type(result) is _Ctx._plain_result_type
            and response._data.get("result") is result
        ):
            response.result = result

    release = None
    if isinstance(temp, Mapping):
        release = temp.pop("__sys_db_release__", None)
    if callable(release):
        await _maybe_await(release())

    if skip_egress:
        if defer_response is not None:
            from tigrbl_atoms.atoms._temp import _response_payload

            shaped = _response_payload(ctx)
            if shaped is not None:
                return shaped
        result_source = ctx.get("result")
        if result_source is None:
            result_source = getattr(ctx.response, "result", None)
        result = _final_result(result_source)
        if result is not None:
            response = ctx.response
            if type(response) is _ResponseState and response._ctx is ctx:
                response.result = result
            else:
                ctx["result"] = result
                if response is not None:
                    response.result = result
        return result

    if getattr(ctx, "response", None) is not None:
        result = getattr(ctx.response, "result", ctx.get("result"))
        result = _unwrap_ctx_result(result)
        if isinstance(result, Mapping) and {"status_code", "headers", "body"}.issubset(
            result
        ):
            body = result.get("body")
            if body is None:
                fallback = ctx.get("result")
                if fallback is not None:
                    result = fallback
        if result is not None:
            ctx["result"] = result
            setattr(ctx.response, "result", result)
        return result

    result = _unwrap_ctx_result(ctx.get("result"))
    if isinstance(result, Mapping) and {"status_code", "headers", "body"}.issubset(
        result
    ):
        body = result.get("body")
        if body is None:
            fallback = ctx.get("result")
            if fallback is not None:
                result = fallback
    if result is not None:
        ctx["result"] = result
    return result


__all__ = ["_invoke"]
