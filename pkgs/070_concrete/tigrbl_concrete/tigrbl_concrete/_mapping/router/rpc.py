from __future__ import annotations

import logging
import inspect
from uuid import UUID
from types import SimpleNamespace
from typing import Any, Dict, Mapping, Optional, Union

from .common import RouterLike, _ensure_router_ns
from ..._concrete import engine_resolver as _resolver
from tigrbl_ops_oltp.crud.helpers.model import _single_pk_name
from ..._mapping.op_resolver import resolve as resolve_ops
from tigrbl_concrete._mapping.invoke import invoke_op
from tigrbl_base._base._rpc_map import _serialize_output

logger = logging.getLogger("uvicorn")
logger.debug("Loaded module v3/mapping/router/rpc")


def _unwrap_runtime_result(value: Any) -> Any:
    current = value
    seen: set[int] = set()
    for _ in range(64):
        marker = id(current)
        if marker in seen:
            break
        seen.add(marker)

        if isinstance(current, Mapping):
            if "result" in current:
                current = current.get("result")
                continue
            if "item" in current:
                current = current.get("item")
                continue
            if "items" in current and isinstance(current.get("items"), list):
                return current
            break

        payload = getattr(current, "response_payload", None)
        if payload is not None:
            current = payload
            continue

        next_result = getattr(current, "result", None)
        if next_result is not None:
            current = next_result
            continue

        response = getattr(current, "response", None)
        if response is not None:
            response_result = getattr(response, "result", None)
            if response_result is not None and response_result is not current:
                current = response_result
                continue

        bag = getattr(current, "bag", None)
        if isinstance(bag, Mapping) and bag.get("result") is not None:
            nested = bag.get("result")
            if nested is not current:
                current = nested
                continue

        in_values = getattr(current, "in_values", None)
        if isinstance(in_values, Mapping) and in_values:
            return dict(in_values)

        break

    if isinstance(current, UUID):
        return str(current)
    if isinstance(current, (str, int, float, bool)) or current is None:
        return current
    if isinstance(current, Mapping):
        return {k: _unwrap_runtime_result(v) for k, v in current.items()}
    if isinstance(current, (list, tuple)):
        return [_unwrap_runtime_result(item) for item in current]

    model_dump = getattr(current, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump()
        except Exception:
            pass

    obj_dict = getattr(current, "__dict__", None)
    if isinstance(obj_dict, dict):
        return {
            k: _unwrap_runtime_result(v)
            for k, v in obj_dict.items()
            if not k.startswith("_")
        }

    return current


def _fallback_resolution(
    router: RouterLike, model_or_name: Union[type, str], alias: str
) -> SimpleNamespace:
    if isinstance(model_or_name, type):
        model = model_or_name
    else:
        tables = getattr(router, "tables", {}) or {}
        model = tables.get(model_or_name)
    if model is None:
        raise AttributeError(f"Unknown model '{model_or_name}'")

    specs = resolve_ops(model)
    spec = next((sp for sp in specs if sp.alias == alias), None)
    target = spec.target if spec is not None else alias
    return SimpleNamespace(model=model, target=target)


async def invoke_bound_operation(
    router, meta, phases, payload, *, ctx, defer_response, cleanup, db=None
):
    """Execute the selected chain and keep its DB alive through completion."""
    if db is None:
        db, release = _resolver.acquire(
            router=router, model=meta.model, op_alias=meta.alias
        )
        if release is not None:

            async def release_db():
                result = release()
                if inspect.isawaitable(result):
                    await result

            cleanup.push_async_callback(release_db)
    def finalize(complete, operation_ctx):
        # The executor builds a private context. Publish its response state
        # to this invocation only, including any error staged by the atoms.
        ctx["temp"] = operation_ctx.get("temp", {})
        defer_response(complete)

    seed = dict(ctx, payload=payload, target=meta.target, router=router)
    if (
        isinstance(payload, Mapping)
        and getattr(meta.model, "__table__", None) is not None
    ):
        keys = tuple(meta.model.__table__.primary_key.columns)
        key = keys[0].name if len(keys) == 1 else None
        if key and key in payload:
            seed["path_params"] = {key: payload[key]}
    return await invoke_op(
        model=meta.model,
        alias=meta.alias,
        db=db,
        ctx=seed,
        phases=phases,
        defer_response=finalize,
    )


async def rpc_call(
    router: RouterLike,
    model_or_name: Union[type, str],
    method: str,
    payload: Any = None,
    *,
    db: Any | None = None,
    request: Any = None,
    ctx: Optional[Dict[str, Any]] = None,
) -> Any:
    """
    Call a registered RPC method by (model, method) pair.
    `model_or_name` may be a model class or its name.
    """
    logger.debug("rpc_call invoked for model=%s method=%s", model_or_name, method)
    _ensure_router_ns(router)

    resolution = _fallback_resolution(router, model_or_name, method)
    mdl = resolution.model
    logger.debug(
        "Resolved operation model=%s alias=%s target=%s",
        getattr(mdl, "__name__", mdl),
        method,
        resolution.target,
    )

    fn = getattr(getattr(mdl, "rpc", SimpleNamespace()), method, None)
    if fn is None:
        logger.debug(
            "RPC method '%s' not found on %s", method, getattr(mdl, "__name__", mdl)
        )
        raise AttributeError(
            f"{getattr(mdl, '__name__', mdl)} has no RPC method '{method}'"
        )

    # Acquire DB if not explicitly provided (op > model > router > app)
    _release_db = None
    if db is None:
        try:
            logger.debug(
                "Acquiring DB for rpc_call %s.%s", getattr(mdl, "__name__", mdl), method
            )
            db, _release_db = _resolver.acquire(
                router=router, model=mdl, op_alias=method
            )
        except Exception:
            logger.exception(
                "DB acquire failed for rpc_call %s.%s; no default configured?",
                getattr(mdl, "__name__", mdl),
                method,
            )
            raise
    else:
        logger.debug(
            "Using provided DB for rpc_call %s.%s",
            getattr(mdl, "__name__", mdl),
            method,
        )

    # Ensure execution context contains basic runtime metadata. In tests or
    # other direct calls there may be no ``request`` object to supply an app
    # reference, which the runtime uses to resolve the opview. When absent, the
    # kernel falls back to cached specs for the given model and alias.
    ctx_dict: Dict[str, Any] = dict(ctx or {})
    # Opportunistically derive path params from the payload when the caller
    # supplies the primary key in the body. Many RPC handlers expect the
    # identifier via ``ctx['path_params']`` (mirroring REST semantics), but
    # test code invokes ``rpc_call`` directly with the id embedded in the
    # payload.  Normalizing here preserves backwards compatibility and keeps
    # default CRUD handlers happy.
    try:
        pk_name = _single_pk_name(mdl)
    except Exception:  # model may not be bound to a table
        pk_name = None

    if pk_name and isinstance(payload, Mapping) and pk_name in payload:
        pp = dict(ctx_dict.get("path_params", {}))
        pp.setdefault(pk_name, payload[pk_name])
        ctx_dict["path_params"] = pp

    try:
        logger.debug("Executing rpc_call %s.%s", getattr(mdl, "__name__", mdl), method)
        result = await fn(payload, db=db, request=request, ctx=ctx_dict)
        is_ctx_result = type(result).__name__.endswith("Ctx")
        if isinstance(result, Mapping) and {
            "model",
            "alias",
            "ctx",
            "serialize",
            "request",
            "db",
        }.issubset(result.keys()):
            invoke_ctx: Dict[str, Any] = dict(result["ctx"])
            invoke_ctx["response_serializer"] = result["serialize"]
            result = await invoke_op(
                request=result["request"],
                db=result["db"],
                model=result["model"],
                alias=result["alias"],
                ctx=invoke_ctx,
            )
        elif is_ctx_result:
            invoke_ctx = dict(ctx_dict)
            invoke_ctx.setdefault("payload", payload)
            invoke_ctx.setdefault("db", db)
            invoke_ctx.setdefault("model", mdl)
            invoke_ctx.setdefault("op", method)
            invoke_ctx.setdefault("method", method)
            invoke_ctx.setdefault("target", getattr(resolution, "target", method))
            serializer = getattr(result, "response_serializer", None)
            if callable(serializer):
                invoke_ctx["response_serializer"] = serializer
            result = await invoke_op(
                request=request,
                db=db,
                model=mdl,
                alias=method,
                ctx=invoke_ctx,
            )
        # The invocation result or raised error is authoritative. Only the
        # compiled handler chain can select a persistence implementation.
        final = _unwrap_runtime_result(result)
        target = getattr(resolution, "target", method)
        final = _serialize_output(mdl, method, target, final)
        if target == "list" and isinstance(final, Mapping):
            items = final.get("items")
            if isinstance(items, list):
                return items
        return final
    finally:
        if _release_db is not None:
            try:
                cleanup = _release_db()
                if inspect.isawaitable(cleanup):
                    await cleanup
                logger.debug(
                    "Released DB for rpc_call %s.%s",
                    getattr(mdl, "__name__", mdl),
                    method,
                )
            except Exception:
                logger.debug(
                    "Non-fatal: error releasing acquired DB session (rpc_call)",
                    exc_info=True,
                )
