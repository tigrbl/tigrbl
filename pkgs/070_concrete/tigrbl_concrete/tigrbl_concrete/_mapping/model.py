from __future__ import annotations

import json
from dataclasses import replace
import inspect
from functools import wraps
import re
from types import SimpleNamespace
from typing import Any, Mapping, Optional, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field, create_model

from tigrbl_concrete._concrete._router import Router
from tigrbl_core._spec.column_spec import ColumnSpec
from tigrbl_core._spec import OpSpec
from tigrbl_core._spec.binding_spec import (
    HttpJsonRpcBindingSpec,
    HttpRestBindingSpec,
    HttpStreamBindingSpec,
    SseBindingSpec,
    WsBindingSpec,
    framing_kind,
    resolve_rest_nested_prefix,
)
from tigrbl_core.config.constants import HOOK_DECLS_ATTR
from tigrbl_core._spec.op_utils import _maybe_await, _unwrap
from tigrbl_core.schema.builder import _build_schema
from tigrbl_core.schema.builder import _strip_parent_fields
from tigrbl_core.schema.builder.helpers import _add_field, _normalize_py_type
from tigrbl_core.schema.utils import (
    _make_bulk_rows_model,
    _make_deleted_response_model,
    namely_model,
)
from tigrbl_base._base._schema_base import SchemaBase
from tigrbl_concrete._runtime_services import compile_opview_from_specs, trace_bound_hook
from tigrbl_typing.phases import HOOK_PHASES

from tigrbl_concrete._mapping.op_resolver import resolve as resolve_ops
from tigrbl_base._base._rpc_map import register_and_attach as register_rpc

from .model_helpers import _ensure_model_namespaces, _filter_specs, _index_specs

MappingKey = tuple[str, str]

_BULK_ROW_TARGETS = set()
_HANDLER_CALL_MODE_CACHE: dict[Any, int] = {}
_CALL_MODEL_AND_CTX = 0
_CALL_CTX_POSITIONAL = 1
_CALL_CTX_KEYWORD = 2
_CALL_NO_ARGS = 3


def _camel_alias(alias: str) -> str:
    return alias.replace("_", " ").title().replace(" ", "")


def _pydantic_field_for_stored(meta: Mapping[str, Any]) -> Field:
    field_kwargs: dict[str, Any] = {}
    max_length = meta.get("max_length")
    if isinstance(max_length, int) and max_length > 0:
        field_kwargs["max_length"] = max_length
    if not bool(meta.get("required", False)):
        field_kwargs["default"] = None
    else:
        field_kwargs["default"] = ...

    extras = {
        key: meta[key]
        for key in ("required_from_client", "server_default", "derived", "from_client")
        if key in meta
    }
    if extras:
        field_kwargs["json_schema_extra"] = extras
    return Field(**field_kwargs)


def _build_persisted_schema(model: type, spec: OpSpec) -> type[BaseModel] | None:
    compiled = compile_opview_from_specs(ColumnSpec.collect(model), spec)
    schema_stored = getattr(compiled, "schema_stored", None)
    if schema_stored is None or not tuple(getattr(schema_stored, "fields", ()) or ()):
        return None

    fields: dict[str, tuple[type | Any, Field]] = {}
    for field_name in tuple(schema_stored.fields):
        meta = schema_stored.by_field.get(field_name, {})
        py_t = _normalize_py_type(meta.get("py_type", Any))
        if py_t is not Any and bool(meta.get("nullable", False)):
            try:
                py_t = py_t | None
            except TypeError:
                pass
        _add_field(
            fields,
            name=field_name,
            py_t=py_t,
            field=_pydantic_field_for_stored(meta),
        )

    model_name = f"{model.__name__}{_camel_alias(spec.alias)}Persisted"
    schema_cls = create_model(  # type: ignore[call-arg]
        model_name,
        __config__=ConfigDict(from_attributes=True, extra="forbid"),
        **fields,
    )
    return namely_model(
        schema_cls,
        name=model_name,
        doc=f"{spec.alias} persisted schema for {model.__name__}",
    )


def _stream_chunk_source(payload: Any) -> Any:
    if isinstance(payload, Mapping):
        chunks = payload.get("chunks")
        if chunks is not None:
            return chunks
        chunk = payload.get("chunk")
        if chunk is not None:
            return (chunk,)
        return (payload,)
    if isinstance(payload, (bytes, bytearray, memoryview, str)):
        return (payload,)
    if isinstance(payload, (list, tuple)):
        return tuple(payload)
    if hasattr(payload, "__aiter__"):
        return payload
    if hasattr(payload, "__iter__"):
        return payload
    return (payload,)


async def _framed_stream_chunks(
    payload: Any,
    *,
    binding: HttpStreamBindingSpec,
    model: type,
    alias: str,
):
    from tigrbl_atoms.protocol_runtime import iter_items

    framing = str(getattr(binding, "framing", "stream") or "stream")
    source = _stream_chunk_source(payload)
    index = 0
    async for item in iter_items(source):
        if framing in {"bytes", "binary"}:
            if isinstance(item, bytes):
                yield item
            elif isinstance(item, bytearray):
                yield bytes(item)
            elif isinstance(item, memoryview):
                yield item.tobytes()
            else:
                yield bytes(item)
            index += 1
            continue
        if framing == "text":
            yield (item if isinstance(item, str) else str(item)).encode("utf-8")
            index += 1
            continue
        if framing == "jsonrpc":
            item = {
                "jsonrpc": "2.0",
                "method": f"{model.__name__}.{alias}.chunk",
                "params": {"index": index, "data": item},
            }
        yield (
            json.dumps(item, ensure_ascii=False, separators=(",", ":"), default=str)
            + "\n"
        ).encode("utf-8")
        index += 1


def _streaming_response_for_result(
    result: Any,
    *,
    binding: HttpStreamBindingSpec,
    model: type,
    alias: str,
) -> Any:
    if hasattr(result, "body_iterator"):
        return result
    from tigrbl_concrete._concrete._streaming_response import StreamingResponse

    framing = str(getattr(binding, "framing", "stream") or "stream")
    media_type = {
        "bytes": "application/octet-stream",
        "binary": "application/octet-stream",
        "text": "text/plain; charset=utf-8",
        "jsonrpc": "application/json",
    }.get(framing, "application/x-ndjson")
    return StreamingResponse(
        _framed_stream_chunks(result, binding=binding, model=model, alias=alias),
        media_type=media_type,
    )


def _bulk_rows_verb(spec: OpSpec) -> str:
    """Return the canonical verb key used for request/response model naming."""
    return spec.alias


_DEFAULT_METHODS: dict[str, tuple[str, ...]] = {
    "create": ("POST",),
    "read": ("GET",),
    "update": ("PATCH",),
    "replace": ("PUT",),
    "merge": ("PATCH",),
    "delete": ("DELETE",),
    "list": ("GET",),
    "clear": ("DELETE",),
    "count": ("GET",),
    "exists": ("GET",),
    "bulk_create": ("POST",),
    "bulk_update": ("PATCH",),
    "bulk_replace": ("PUT",),
    "bulk_merge": ("PATCH",),
    "bulk_delete": ("DELETE",),
    "aggregate": ("POST",),
    "group_by": ("POST",),
    "publish": ("POST",),
    "subscribe": ("GET",),
    "tail": ("GET",),
    "upload": ("POST",),
    "download": ("GET",),
    "append_chunk": ("POST",),
    "send_datagram": ("POST",),
    "checkpoint": ("POST",),
    "open_bidi_stream": ("POST",),
    "open_unidi_stream": ("POST",),
    "close_stream": ("POST",),
    "close_session": ("POST",),
    "custom": ("POST",),
}
_REALTIME_TARGETS = {
    "publish",
    "subscribe",
    "tail",
    "upload",
    "download",
    "append_chunk",
    "send_datagram",
    "checkpoint",
}
_WEBTRANSPORT_CONTROL_TARGETS = {
    "open_bidi_stream",
    "open_unidi_stream",
    "close_stream",
    "close_session",
}


def _call_op_handler(handler: Any, model: type, ctx: Any) -> Any:
    """Invoke op handlers with a compatible calling convention.

    Decorated handlers are often class-bound by the time they are attached to
    runtime hooks. In that case they expect only ``ctx``. Unbound callables may
    still expect ``(model, ctx)``. This helper normalizes invocation so both
    forms work.
    """

    cache_key = getattr(handler, "__func__", handler)
    mode = _HANDLER_CALL_MODE_CACHE.get(cache_key)
    if mode is None:
        params = inspect.signature(handler).parameters
        positional = [
            p
            for p in params.values()
            if p.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        has_varargs = any(
            p.kind == inspect.Parameter.VAR_POSITIONAL for p in params.values()
        )
        if has_varargs or len(positional) >= 2:
            mode = _CALL_MODEL_AND_CTX
        elif len(positional) == 1:
            mode = _CALL_CTX_POSITIONAL
        elif "ctx" in params:
            mode = _CALL_CTX_KEYWORD
        else:
            mode = _CALL_NO_ARGS
        _HANDLER_CALL_MODE_CACHE[cache_key] = mode

    if mode == _CALL_MODEL_AND_CTX:
        return handler(model, ctx)
    if mode == _CALL_CTX_POSITIONAL:
        return handler(ctx)
    if mode == _CALL_CTX_KEYWORD:
        return handler(ctx=ctx)
    return handler()


def _has_rpc_binding(specs: Tuple[OpSpec, ...]) -> bool:
    for spec in specs:
        for binding in tuple(getattr(spec, "bindings", ()) or ()):
            if isinstance(binding, HttpJsonRpcBindingSpec):
                return True
    return False


def _attach_model_rpc_call(model: type, specs: Tuple[OpSpec, ...]) -> None:
    """Attach ``model.rpc_call(...)`` when the model exposes RPC bindings."""
    if hasattr(model, "rpc_call") and callable(getattr(model, "rpc_call")):
        return
    if not _has_rpc_binding(specs):
        return

    async def _model_rpc_call(
        method: str,
        payload: Any = None,
        *,
        db: Any | None = None,
        request: Any = None,
        ctx: dict[str, Any] | None = None,
    ) -> Any:
        from .router.rpc import rpc_call as _rpc_call

        return await _rpc_call(
            model,
            model,
            method,
            payload,
            db=db,
            request=request,
            ctx=ctx,
        )

    setattr(model, "rpc_call", _model_rpc_call)


def bind(
    model: type,
    *,
    router: Any | None = None,
    only_keys: Optional[Set[MappingKey]] = None,
) -> Tuple[OpSpec, ...]:
    specs = tuple(_filter_specs(tuple(resolve_ops(model)), only_keys))
    all_specs = _materialize_handlers(model, specs)
    _bind_model_hooks(model, all_specs)
    _materialize_schemas(model, all_specs)

    register_rpc(model, all_specs)

    _materialize_rest_router(model, all_specs, router=router)

    return all_specs


def _build_raw_handler(model: type, spec: OpSpec):
    target = getattr(spec, "target", "custom")

    if callable(getattr(spec, "handler", None)):
        handler = spec.handler

        @wraps(handler)
        async def _raw(ctx: Any):
            result = _call_op_handler(handler, model, dict(ctx or {}))
            if inspect.isawaitable(result):
                return await result
            return result

        return _raw

    if target == "custom":
        # Custom target with no handler yet (e.g. op_alias before op_ctx bind).
        # Return a noop that will be replaced once the handler is bound.
        async def _noop_raw(ctx: Any):
            return None

        _noop_raw.__name__ = f"{model.__name__}_custom_noop"
        return _noop_raw

    if target in _REALTIME_TARGETS:
        import tigrbl_ops_realtime as _core
    elif target in _WEBTRANSPORT_CONTROL_TARGETS:
        import tigrbl_ops_webtransport as _core
    elif target in {"aggregate", "group_by"}:
        import tigrbl_ops_olap as _core
    else:
        import tigrbl_ops_oltp as _core

    try:
        core_fn = getattr(_core, target)
    except AttributeError:
        async def _unsupported_raw(ctx: Any):
            from tigrbl_typing.status.exceptions import HTTPException

            raise HTTPException(
                status_code=501,
                detail=f"Operation target '{target}' is declared but not implemented",
            )

        _unsupported_raw.__name__ = f"{model.__name__}_{target}_unsupported"
        return _unsupported_raw

    @wraps(core_fn)
    async def _raw(ctx: Any):
        ctx_dict = dict(ctx or {})
        db = ctx_dict.get("db") or ctx_dict.get("_raw_db")
        payload = ctx_dict.get("payload")
        params = ctx_dict.get("path_params")
        ident = None
        if isinstance(params, dict):
            ident = params.get("id", params.get("item_id"))

        if target in {"read", "delete", "exists"}:
            return await core_fn(model, ident, db=db)
        if target in {"create", "list", "clear", "bulk_create", "bulk_delete"}:
            return await core_fn(model, payload, db=db)
        if target in {
            "update",
            "replace",
            "merge",
            "bulk_update",
            "bulk_replace",
            "bulk_merge",
        }:
            return await core_fn(model, ident, payload, db=db)
        if target in _REALTIME_TARGETS or target in _WEBTRANSPORT_CONTROL_TARGETS:
            return await core_fn(payload or {})
        if target in {"aggregate", "group_by"}:
            return await core_fn(payload or {})
        return await core_fn(model, payload, db=db)

    return _raw


def _prepare_handler_ctx(
    model: type,
    spec: OpSpec,
    ctx: Any,
    *,
    request: Any | None,
    db: Any | None,
    payload: Any,
    path_params: Mapping[str, Any] | None,
    query_params: Mapping[str, Any] | None,
) -> dict[str, Any]:
    seed = dict(ctx or {}) if isinstance(ctx, Mapping) else {}
    alias = str(getattr(spec, "alias", ""))
    target = str(getattr(spec, "target", alias))

    if payload is not None:
        seed["payload"] = payload
    if db is not None:
        seed["db"] = db
    if request is not None:
        seed["request"] = request
    if path_params is not None:
        seed["path_params"] = dict(path_params)
    if query_params is not None:
        seed["query_params"] = dict(query_params)

    seed.setdefault("model", model)
    seed.setdefault("op", alias)
    seed.setdefault("method", alias)
    seed.setdefault("target", target)
    return seed


def _build_lifecycle_handler(
    model: type,
    spec: OpSpec,
    *,
    include_ingress: bool,
    include_egress: bool,
    include_post_commit: bool,
    name: str,
):
    alias = str(getattr(spec, "alias", ""))

    async def _call(
        ctx: Any = None,
        *,
        request: Any | None = None,
        db: Any | None = None,
        payload: Any = None,
        path_params: Mapping[str, Any] | None = None,
        query_params: Mapping[str, Any] | None = None,
    ) -> Any:
        from .invoke import invoke_op

        seed = _prepare_handler_ctx(
            model,
            spec,
            ctx,
            request=request,
            db=db,
            payload=payload,
            path_params=path_params,
            query_params=query_params,
        )
        seed["skip_ingress"] = not include_ingress
        seed["skip_egress"] = not include_egress
        seed["skip_post_commit"] = not include_post_commit

        return await invoke_op(
            request=seed.get("request"),
            db=seed.get("db"),
            model=model,
            alias=alias,
            ctx=seed,
        )

    _call.__name__ = f"{model.__name__}_{alias}_{name}"
    _call.__qualname__ = _call.__name__
    _call.__doc__ = f"{name} entrypoint for {model.__name__}.{alias}"
    return _call


def _build_core_handler(model: type, spec: OpSpec, core_callable: Any):
    alias = str(getattr(spec, "alias", ""))

    async def _call(
        ctx: Any = None,
        *,
        request: Any | None = None,
        db: Any | None = None,
        payload: Any = None,
        path_params: Mapping[str, Any] | None = None,
        query_params: Mapping[str, Any] | None = None,
    ) -> Any:
        seed = _prepare_handler_ctx(
            model,
            spec,
            ctx,
            request=request,
            db=db,
            payload=payload,
            path_params=path_params,
            query_params=query_params,
        )
        if getattr(core_callable, "__tigrbl_ctx_wrapper__", False):
            result = core_callable(ctx=seed)
        else:
            result = core_callable(seed)
        if inspect.isawaitable(result):
            return await result
        return result

    _call.__name__ = f"{model.__name__}_{alias}_core"
    _call.__qualname__ = _call.__name__
    _call.__doc__ = f"core entrypoint for {model.__name__}.{alias}"
    return _call


def _materialize_handlers(model: type, specs: Tuple[OpSpec, ...]) -> Tuple[OpSpec, ...]:
    from .._concrete.engine_resolver import register_declared_engine

    for spec in specs:
        register_declared_engine(model, spec)
    if any(getattr(spec, "transfer", None) is not None for spec in specs):
        from .transfers import http_handler, provider_handler

        def adapt(spec):
            if getattr(spec, "transfer", None) is None or spec.target not in ("upload", "download"):
                return spec
            handler = spec.handler or provider_handler(spec, model, model.__tablename__)
            endpoint = http_handler(spec.target, handler, spec.transfer, spec.handler is None)
            return replace(spec, handler=endpoint, core=endpoint, core_raw=endpoint)

        specs = tuple(adapt(spec) for spec in specs)
    specs = _normalize_bindings(model, tuple(specs))
    _ensure_model_namespaces(model)
    all_specs, by_key, by_alias = _index_specs(specs)
    model.ops = SimpleNamespace(all=all_specs, by_key=by_key, by_alias=by_alias)
    model.opspecs = model.ops

    handlers = SimpleNamespace()
    for spec in all_specs:
        alias_ns = getattr(handlers, spec.alias, None)
        if not isinstance(alias_ns, SimpleNamespace):
            alias_ns = SimpleNamespace()
            setattr(handlers, spec.alias, alias_ns)

        raw = _build_raw_handler(model, spec)
        core = _build_core_handler(
            model,
            spec,
            getattr(spec, "core", None) or getattr(spec, "core_raw", None) or raw,
        )
        invoke = _build_lifecycle_handler(
            model,
            spec,
            include_ingress=True,
            include_egress=True,
            include_post_commit=True,
            name="invoke",
        )
        dispatch = _build_lifecycle_handler(
            model,
            spec,
            include_ingress=False,
            include_egress=False,
            include_post_commit=False,
            name="dispatch",
        )
        setattr(alias_ns, "raw", raw)
        setattr(alias_ns, "handler", raw)
        setattr(alias_ns, "invoke", invoke)
        setattr(alias_ns, "dispatch", dispatch)
        setattr(alias_ns, "core", core)
        setattr(alias_ns, "core_raw", getattr(spec, "core_raw", None) or raw)

    # Compatibility alias used by tests and older mapping helpers.
    model.handlers = handlers
    _attach_model_rpc_call(model, specs)
    return all_specs


def _resolve_schema_arg(model: type, arg: Any) -> Any:
    if arg is None:
        return None
    if isinstance(arg, str):
        if arg == "raw":
            return None
        alias, _, kind = arg.partition(".")
        kind = kind or "out"
        ns = getattr(getattr(model, "schemas", SimpleNamespace()), alias, None)
        if ns is None:
            raise KeyError(f"Unknown schema alias '{alias}' on {model.__name__}")
        attr = {
            "in": "in_",
            "persisted": "persisted",
            "out": "out",
        }.get(kind, "out")
        return getattr(ns, attr, None)
    if inspect.isclass(arg):
        return arg
    alias = getattr(arg, "alias", None)
    kind = getattr(arg, "kind", "out")
    if alias:
        ns = getattr(getattr(model, "schemas", SimpleNamespace()), alias, None)
        if ns is None:
            raise KeyError(f"Unknown schema alias '{alias}' on {model.__name__}")
        attr = {
            "in": "in_",
            "persisted": "persisted",
            "out": "out",
        }.get(kind, "out")
        return getattr(ns, attr, None)
    if callable(arg):
        return arg(model)
    return arg


def _schema_io_kwargs(
    model: type,
    verb: str,
    *,
    direction: str,
) -> dict[str, Set[str]]:
    """Select schema fields from Column IO declarations for one direction."""
    if verb.startswith("bulk_"):
        return {}
    specs = ColumnSpec.collect(model)
    if not specs:
        return {}

    included: Set[str] = set()
    for name, column in specs.items():
        io = getattr(column, "io", None)
        in_verbs = set(getattr(io, "in_verbs", ()) or ())
        out_verbs = set(getattr(io, "out_verbs", ()) or ())
        selected = in_verbs if direction == "in" else out_verbs
        if verb in selected or not (in_verbs or out_verbs):
            included.add(name)

    if included:
        return {"include": included}
    return {"exclude": set(specs)}


def _materialize_schemas(model: type, specs: Tuple[OpSpec, ...]) -> None:
    schemas = getattr(model, "schemas", None)
    if not isinstance(schemas, SimpleNamespace):
        schemas = SimpleNamespace()
        setattr(model, "schemas", schemas)

    declared = SchemaBase.collect(model)
    for alias, kinds in (declared or {}).items():
        alias_ns = getattr(schemas, alias, None)
        if not isinstance(alias_ns, SimpleNamespace):
            alias_ns = SimpleNamespace()
            setattr(schemas, alias, alias_ns)
        if "in" in kinds:
            setattr(alias_ns, "in_", kinds["in"])
        if "out" in kinds:
            setattr(alias_ns, "out", kinds["out"])

    raw_nested = resolve_rest_nested_prefix(model) or ""
    nested_vars = set(re.findall(r"{(\w+)}", raw_nested))

    for spec in specs:
        alias_ns = getattr(schemas, spec.alias, None)
        if not isinstance(alias_ns, SimpleNamespace):
            alias_ns = SimpleNamespace()
            setattr(schemas, spec.alias, alias_ns)

        if not hasattr(alias_ns, "in_"):
            request_model = None
            if spec.target != "custom":
                request_model = _build_schema(
                    model,
                    verb=spec.target,
                    name=f"{model.__name__}{spec.alias.replace('_', ' ').title().replace(' ', '')}Request",
                    **_schema_io_kwargs(model, spec.target, direction="in"),
                )
            setattr(alias_ns, "in_", request_model)

        if not hasattr(alias_ns, "out"):
            if spec.target in ("clear", "delete"):
                response_item_model = _make_deleted_response_model(model, spec.alias)
            else:
                response_verb = "read" if spec.target == "create" else spec.target
                response_item_model = _build_schema(
                    model,
                    verb=response_verb,
                    name=f"{model.__name__}{spec.alias.replace('_', ' ').title().replace(' ', '')}Response",
                    **_schema_io_kwargs(model, spec.target, direction="out"),
                )
            setattr(alias_ns, "out", response_item_model)

        if spec.request_model is not None:
            setattr(alias_ns, "in_", _resolve_schema_arg(model, spec.request_model))
        if spec.response_model is not None:
            setattr(alias_ns, "out", _resolve_schema_arg(model, spec.response_model))

        if not hasattr(alias_ns, "persisted"):
            persisted_model = _build_persisted_schema(model, spec)
            if persisted_model is not None:
                setattr(alias_ns, "persisted", persisted_model)

        if nested_vars and not spec.alias.startswith("bulk_"):
            in_model = getattr(alias_ns, "in_", None)
            setattr(
                alias_ns,
                "in_",
                _strip_nested_parent_fields(model, spec.target, in_model, nested_vars),
            )

    _specs_by_alias: dict[str, OpSpec] = {}
    for spec in specs:
        _specs_by_alias[spec.alias] = spec

    for spec in specs:
        if spec.alias == spec.target:
            continue
        alias_ns = getattr(schemas, spec.alias, None)
        target_ns = getattr(schemas, spec.target, None)
        if not isinstance(alias_ns, SimpleNamespace):
            continue
        # Find the target spec to check if it has explicit schema overrides
        target_spec = _specs_by_alias.get(spec.target)
        target_has_req_override = (
            target_spec is not None
            and getattr(target_spec, "request_model", None) is not None
        )
        target_has_resp_override = (
            target_spec is not None
            and getattr(target_spec, "response_model", None) is not None
        )
        if (
            isinstance(target_ns, SimpleNamespace)
            and spec.request_model is None
            and getattr(target_ns, "in_", None) is not None
            and (getattr(alias_ns, "in_", None) is None or target_has_req_override)
        ):
            setattr(alias_ns, "in_", getattr(target_ns, "in_"))
        if (
            isinstance(target_ns, SimpleNamespace)
            and spec.response_model is None
            and getattr(target_ns, "out", None) is not None
            and (getattr(alias_ns, "out", None) is None or target_has_resp_override)
        ):
            setattr(alias_ns, "out", getattr(target_ns, "out"))
        if (
            isinstance(target_ns, SimpleNamespace)
            and getattr(target_ns, "persisted", None) is not None
            and getattr(alias_ns, "persisted", None) is None
        ):
            setattr(alias_ns, "persisted", getattr(target_ns, "persisted"))

        # Keep explicit schema overrides as-is so OpenAPI components preserve
        # developer-provided model names (e.g., ``EchoIn``/``EchoOut``).

        # Bulk routes keep explicit object request/response models produced by
        # ``_build_schema`` so OpenAPI component names remain stable.


def _is_array_schema_model(schema_model: Any) -> bool:
    if not hasattr(schema_model, "model_json_schema"):
        return False
    try:
        schema = schema_model.model_json_schema()
    except Exception:
        return False
    return schema.get("type") == "array"


def _strip_nested_parent_fields(
    model: type,
    verb: str,
    schema_model: Any,
    drop: set[str],
) -> Any:
    if not (
        schema_model
        and inspect.isclass(schema_model)
        and issubclass(schema_model, BaseModel)
    ):
        return schema_model

    if _is_array_schema_model(schema_model):
        root = getattr(schema_model, "model_fields", {}).get("root")
        ann = getattr(root, "annotation", None) if root is not None else None
        origin = getattr(ann, "__origin__", None)
        args = getattr(ann, "__args__", ())
        if origin is list and args:
            inner = args[0]
            if inspect.isclass(inner) and issubclass(inner, BaseModel):
                pruned = _strip_parent_fields(inner, drop=drop)
                return _make_bulk_rows_model(model, verb, pruned)

    return _strip_parent_fields(schema_model, drop=drop)


def _bind_model_hooks(model: type, specs: Tuple[OpSpec, ...]) -> None:
    visible_aliases = {spec.alias for spec in specs}
    spec_by_alias: dict[str, OpSpec] = {}
    for spec in specs:
        spec_by_alias.setdefault(spec.alias, spec)

    if not visible_aliases:
        return

    hooks_root = getattr(model, "hooks", None)
    if hooks_root is None:
        hooks_root = SimpleNamespace()
        model.hooks = hooks_root

    alias_map = _mro_alias_map(model)
    collected = _collect_decorated_hooks(
        model,
        visible_aliases,
        alias_map,
        spec_by_alias,
    )
    # Operation-local HookSpec functions take ctx directly. A wildcard here
    # applies only to the operation that declared it.
    from tigrbl_core._spec.hook_spec import HookSpec

    for alias, spec in spec_by_alias.items():
        local = (h for h in spec.hooks if isinstance(h, HookSpec))
        for hook in sorted(local, key=lambda h: h.order):
            if alias not in _resolve_hook_ops(hook.ops, visible_aliases, alias_map):
                continue
            if not _hook_matches_spec(hook, spec):
                continue
            if hook.framing and not any(
                getattr(getattr(binding, "framing", None), "kind", None) in hook.framing
                for binding in spec.bindings
            ):
                continue
            phase = _phase_name(hook.phase)

            step = _adapt_hook_callable(hook.fn, phase)
            if hook.when is not None:
                step = _conditional_hook(step, hook.when)
            collected.setdefault(alias, {}).setdefault(phase, []).append(step)

    from tigrbl_concrete.callbacks import collect_callbacks

    for alias, phase, callback in collect_callbacks(model, visible_aliases):
        collected.setdefault(alias, {}).setdefault(phase, []).append(callback)
    _merge_hooks_map(
        collected, getattr(model, "__tigrbl_hooks__", {}) or {}, visible_aliases
    )
    _merge_hooks_map(
        collected,
        getattr(model, "__tigrbl_router_hooks__", {}) or {},
        visible_aliases,
    )

    for alias in visible_aliases:
        alias_ns = getattr(hooks_root, alias, None)
        if alias_ns is None:
            alias_ns = SimpleNamespace()
            setattr(hooks_root, alias, alias_ns)
        phase_map = collected.get(alias, {})
        for phase in HOOK_PHASES:
            setattr(alias_ns, phase, list(phase_map.get(phase, ())))

        if not getattr(alias_ns, "HANDLER", ()):
            op_spec = spec_by_alias.get(alias)
            op_handler = (
                getattr(op_spec, "handler", None) if op_spec is not None else None
            )
            label = f"hook:wire:tigrbl:core:crud:ops:{alias}@HANDLER"

            target = getattr(op_spec, "target", None)
            bound_custom_handler = callable(op_handler) and (
                target == "custom" or getattr(op_spec, "transfer", None) is not None
            )
            # Transactional CRUD keeps its persistence step. A transaction-free
            # handler supplies the final result without a database fallback.
            sets_result = bound_custom_handler or (
                alias in {"update", "replace"} and target == alias
            ) or getattr(op_spec, "tx_scope", None) == "none"

            async def _default_handler_step(
                ctx: Any, _handler=op_handler, _sets_result=sets_result
            ) -> Any:
                if callable(_handler):
                    if getattr(_handler, "__tigrbl_ctx_wrapper__", False):
                        result = _handler(ctx=ctx)
                    else:
                        result = _handler(ctx)
                    if inspect.isawaitable(result):
                        result = await result
                    if _sets_result and result is not None and result is not ctx:
                        ctx["result"] = result
                    return result
                return None

            if op_spec is not None and getattr(op_spec, "target", None):
                try:
                    import tigrbl_ops_oltp as _core

                    core_handler = getattr(_core, str(op_spec.target), None)
                except Exception:
                    core_handler = None

                if callable(core_handler):
                    _default_handler_step.__name__ = core_handler.__name__
                    _default_handler_step.__qualname__ = core_handler.__qualname__
                    _default_handler_step.__module__ = core_handler.__module__
                else:
                    _default_handler_step.__qualname__ = str(op_spec.target)

            setattr(_default_handler_step, "__tigrbl_label", label)

            if bound_custom_handler:
                setattr(_default_handler_step, "__tigrbl_bound_custom_handler__", True)
            alias_ns.HANDLER = [_default_handler_step]

        handlers_root = getattr(model, "handlers", None)
        handler_ns = getattr(handlers_root, alias, None) if handlers_root else None
        if isinstance(handler_ns, SimpleNamespace):
            setattr(handler_ns, "hooks", alias_ns)


def _mro_alias_map(model: type) -> dict[str, str]:
    merged: dict[str, str] = {}
    for base in reversed(model.__mro__):
        merged.update(getattr(base, "__tigrbl_aliases__", {}) or {})
    return merged


def _collect_decorated_hooks(
    model: type,
    visible_aliases: set[str],
    alias_map: dict[str, str],
    spec_by_alias: dict[str, OpSpec],
) -> dict[str, dict[str, list[Any]]]:
    out: dict[str, dict[str, list[Any]]] = {}
    for base in reversed(model.__mro__):
        for attr in vars(base).values():
            func = _unwrap(attr)
            decls = getattr(func, HOOK_DECLS_ATTR, None)
            if not decls:
                continue
            for decl in decls:
                phase_name = _phase_name(decl.phase)
                for op in _resolve_hook_ops(decl.ops, visible_aliases, alias_map):
                    spec = spec_by_alias.get(op)
                    if spec is None or not _hook_matches_spec(decl, spec):
                        continue
                    out.setdefault(op, {}).setdefault(phase_name, []).append(
                        _wrap_ctx_hook(model, decl.fn, phase_name)
                    )
    return out


def _resolve_hook_ops(
    ops: Any,
    visible_aliases: set[str],
    alias_map: dict[str, str],
) -> tuple[str, ...]:
    if ops == "*":
        return tuple(visible_aliases)
    if isinstance(ops, str):
        values = (ops,)
    else:
        values = tuple(ops or ())
    resolved: list[str] = []
    for value in values:
        alias = value if value in visible_aliases else alias_map.get(value, value)
        if alias in visible_aliases:
            resolved.append(alias)
    return tuple(resolved)


def _binding_tokens(spec: OpSpec) -> set[str]:
    tokens: set[str] = set()
    for binding in tuple(getattr(spec, "bindings", ()) or ()):
        proto = str(getattr(binding, "proto", "") or "").lower()
        if proto:
            tokens.add(proto)
            tokens.update(part for part in proto.split(".") if part)
        name = binding.__class__.__name__.replace("BindingSpec", "").lower()
        if name:
            tokens.add(name)
    return tokens


def _op_family(spec: OpSpec) -> str:
    target = str(getattr(spec, "target", "custom") or "custom")
    if target.startswith("bulk_"):
        return "bulk"
    if target == "custom":
        return "custom"
    return "crud"


def _hook_matches_spec(decl: Any, spec: OpSpec) -> bool:
    decl_bindings = tuple(
        str(item).lower() for item in (getattr(decl, "bindings", ()) or ())
    )
    if decl_bindings:
        op_bindings = _binding_tokens(spec)
        if not any(item in op_bindings for item in decl_bindings):
            return False

    decl_exchange = getattr(decl, "exchange", None)
    if decl_exchange is not None and decl_exchange != getattr(spec, "exchange", None):
        return False

    decl_family = tuple(
        str(item).lower() for item in (getattr(decl, "family", ()) or ())
    )
    if decl_family and _op_family(spec) not in decl_family:
        return False

    decl_subevents = {
        str(item) for item in (getattr(decl, "subevents", ()) or ())
    }
    if decl_subevents:
        op_subevents = {str(item) for item in (getattr(spec, "subevents", ()) or ())}
        if not op_subevents.intersection(decl_subevents):
            return False

    return True


def _wrap_ctx_hook(model: type, fn: Any, phase: str):
    is_async_bound = inspect.iscoroutinefunction(fn)
    name = getattr(fn, "__name__", type(fn).__name__)

    @wraps(fn)
    async def _step(ctx: Any) -> Any:
        if phase in {"POST_COMMIT", "POST_RESPONSE"}:
            seeded = ctx.get("result")
            if seeded is None:
                seeded = ctx.get("obj")
            if seeded is None:
                seeded = ctx.get("objs")
            if seeded is None:
                seeded = {}
            elif hasattr(seeded, "__table__"):
                seeded = {
                    col.name: getattr(seeded, col.name)
                    for col in seeded.__table__.columns
                }
            ctx["result"] = seeded

        if phase == "POST_RESPONSE":
            response = ctx.get("response")
            if response is not None and getattr(response, "result", None) is None:
                response.result = ctx.get("result")
        bound = fn.__get__(model, model)
        with trace_bound_hook(ctx, name, phase):
            if is_async_bound:
                return await bound(ctx)
            return await _maybe_await(bound(ctx))

    return _step


def _merge_hooks_map(
    target: dict[str, dict[str, list[Any]]],
    source: Any,
    visible_aliases: set[str],
) -> None:
    if not isinstance(source, dict):
        return
    for alias, phase_map in source.items():
        if alias == "*":
            aliases = tuple(visible_aliases)
        else:
            aliases = (str(alias),)
        if not isinstance(phase_map, dict):
            continue
        for resolved_alias in aliases:
            phases = target.setdefault(resolved_alias, {})
            for phase, hooks in phase_map.items():
                phase_name = _phase_name(phase)
                bucket = phases.setdefault(phase_name, [])
                for hook in tuple(hooks or ()):
                    fn = getattr(hook, "fn", hook)
                    if callable(fn):
                        bucket.append(_adapt_hook_callable(fn, phase_name))


def _phase_name(phase: Any) -> str:
    value = getattr(phase, "value", phase)
    return str(value)


def _conditional_hook(step, predicate):
    @wraps(step)
    async def guarded(ctx):
        if predicate(ctx):
            return await step(ctx)

    return guarded


def _adapt_hook_callable(fn: Any, phase: str):
    sig = inspect.signature(fn)
    name = getattr(fn, "__name__", type(fn).__name__)
    positional = [
        p
        for p in sig.parameters.values()
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    takes_ctx_only = len(positional) <= 1 and not any(
        p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
    )
    io_key = "payload" if phase.startswith("PRE_") else "result"
    if phase.startswith("ON_"):
        io_key = "error"

    @wraps(fn)
    async def _step(ctx: Any) -> Any:
        with trace_bound_hook(ctx, name, phase):
            if takes_ctx_only:
                return await _maybe_await(fn(ctx))

            return await _maybe_await(
                fn(
                    ctx.get(io_key),
                    db=ctx.get("db"),
                    request=ctx.get("request"),
                    ctx=ctx,
                )
            )

    return _step


def _normalize_bindings(model: type, specs: Tuple[OpSpec, ...]) -> Tuple[OpSpec, ...]:
    normalized: list[OpSpec] = []
    for spec in specs:
        merged = list(tuple(getattr(spec, "bindings", ()) or ()))
        has_declared_bindings = bool(merged)
        if spec.expose_routes and not has_declared_bindings:
            for path, methods in _rest_bindings_for_spec(model, spec):
                binding = _default_route_binding(spec, path, methods)
                if binding not in merged:
                    merged.append(binding)

        if spec.expose_rpc and not has_declared_bindings:
            rpc_binding = HttpJsonRpcBindingSpec(
                proto="http.jsonrpc",
                rpc_method=f"{model.__name__}.{spec.alias}",
            )
            if rpc_binding not in merged:
                merged.append(rpc_binding)

        if spec.expose_method:
            for binding in tuple(getattr(spec, "bindings", ()) or ()):
                if (
                    isinstance(binding, WsBindingSpec)
                    and framing_kind(binding.framing) == "jsonrpc"
                ):
                    rpc_binding = HttpJsonRpcBindingSpec(
                        proto="http.jsonrpc",
                        rpc_method=f"{model.__name__}.{spec.alias}",
                    )
                    if rpc_binding not in merged:
                        merged.append(rpc_binding)

        normalized.append(replace(spec, bindings=tuple(merged)))

    return tuple(normalized)


def _default_route_binding(
    spec: OpSpec,
    path: str,
    methods: tuple[str, ...],
) -> HttpRestBindingSpec | HttpStreamBindingSpec | SseBindingSpec:
    exchange = getattr(spec, "exchange", "request_response")
    if exchange == "server_stream" and getattr(spec,"transfer",None) is None:
        return HttpStreamBindingSpec(
            proto="http.stream",
            path=path,
            methods=tuple(str(method).upper() for method in methods),
        )
    return HttpRestBindingSpec(
        proto="http.rest",
        methods=tuple(str(method).upper() for method in methods),
        path=path,
    )


def _default_path_suffix(spec: OpSpec) -> str | None:
    if spec.alias != spec.target:
        return f"/{spec.alias}"
    return None


def _model_resource_name(model: type) -> str:
    model_dict = vars(model)
    resource = model_dict.get("resource_name") or model_dict.get("__resource__")
    if isinstance(resource, str) and resource:
        return resource
    return model.__name__.lower()


def _path_for_spec(model: type, spec: OpSpec) -> str:
    resource = _model_resource_name(model)
    nested_prefix = (resolve_rest_nested_prefix(model) or "").rstrip("/")
    suffix = (
        spec.path_suffix if spec.path_suffix is not None else _default_path_suffix(spec)
    )
    suffix = (suffix or "").strip()
    if suffix and not suffix.startswith("/"):
        suffix = f"/{suffix}"

    member_target = {"read", "update", "replace", "merge", "delete"}
    if nested_prefix:
        base = nested_prefix
        if not base.endswith(f"/{resource}"):
            base = f"{base}/{resource}"
        if spec.arity == "member" or spec.target in member_target:
            return f"{base}/{{item_id}}{suffix}"
        return f"{base}{suffix}"

    if spec.arity == "member" or spec.target in member_target:
        return f"/{resource}/{{item_id}}{suffix}"
    return f"/{resource}{suffix}"


def _rest_bindings_for_spec(
    model: type, spec: OpSpec
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    bindings: list[tuple[str, tuple[str, ...]]] = []
    for binding in tuple(getattr(spec, "bindings", ()) or ()):  # pragma: no branch
        if not isinstance(
            binding,
            (HttpRestBindingSpec, HttpStreamBindingSpec, SseBindingSpec),
        ):
            continue
        methods = tuple(str(method).upper() for method in binding.methods)
        bindings.append((binding.path, methods))

    if bindings:
        return tuple(bindings)

    if not spec.expose_routes:
        return ()

    methods = tuple(spec.http_methods or _DEFAULT_METHODS.get(spec.target, ("POST",)))
    return (
        (_path_for_spec(model, spec), tuple(str(method).upper() for method in methods)),
    )


def _materialize_rest_router(
    model: type,
    specs: Tuple[OpSpec, ...],
    *,
    router: Any | None,
) -> None:
    model_rest = getattr(model, "rest", None)
    model_router = getattr(model_rest, "router", None)
    if model_router is None:
        model_router = Router(dependencies=getattr(router, "rest_dependencies", None))
        if model_rest is None:
            model.rest = SimpleNamespace(router=model_router)
        else:
            model_rest.router = model_router

    existing_routes = {
        (
            str(getattr(route, "path", "")),
            tuple(
                sorted(
                    str(method).upper()
                    for method in getattr(route, "methods", ()) or ()
                )
            ),
            (
                getattr(route, "name", "").split(".", 1)[1]
                if "." in str(getattr(route, "name", ""))
                else getattr(route, "name", "")
            ),
        )
        for route in tuple(getattr(model_router, "routes", ()) or ())
    }

    aliases = {spec.alias for spec in specs}
    suppressed_aliases = set()
    if "bulk_create" in aliases:
        suppressed_aliases.add("create")
    if "bulk_delete" in aliases:
        suppressed_aliases.add("clear")

    def _make_materialized_endpoint(alias: str, target: str, binding: Any):
        async def _materialized_endpoint(
            request: Any = None,
            body: Any = None,
            query: dict[str, Any] | None = None,
            **path_params: Any,
        ) -> Any:
            from tigrbl_concrete._concrete import engine_resolver as _resolver
            from .invoke import invoke_op

            db = None
            release = None
            if target != "custom":
                db, release = _resolver.acquire(
                    router=router,
                    model=model,
                    op_alias=alias,
                )

            payload = body
            if payload is None:
                payload = dict(query or {})
            ctx = {
                "request": request,
                "path_params": dict(path_params or {}),
                "payload": payload,
                "query_params": dict(query or {}),
                "temp": (
                    {"__sys_db_release__": release} if callable(release) else {}
                ),
            }
            result = await invoke_op(
                request=request,
                db=db,
                model=model,
                alias=alias,
                ctx=ctx,
            )
            if isinstance(binding, HttpStreamBindingSpec):
                return _streaming_response_for_result(
                    result,
                    binding=binding,
                    model=model,
                    alias=alias,
                )
            return result

        _materialized_endpoint.__name__ = f"{model.__name__}_{alias}_route"
        return _materialized_endpoint

    # Remove REST bindings from suppressed specs so the kernel plan
    # does not create templated route entries that shadow bulk ops.
    if suppressed_aliases:
        ops_ns = getattr(model, "ops", None)
        if ops_ns is not None:
            updated_all: list[Any] = []
            for sp in getattr(ops_ns, "all", ()) or ():
                if sp.alias in suppressed_aliases:
                    stripped = replace(
                        sp,
                        bindings=tuple(
                            b
                            for b in (sp.bindings or ())
                            if not isinstance(b, HttpRestBindingSpec)
                        ),
                    )
                    updated_all.append(stripped)
                else:
                    updated_all.append(sp)
            ops_ns.all = tuple(updated_all)

    for spec in specs:
        if spec.alias in suppressed_aliases:
            continue
        route_bindings = tuple(
            binding
            for binding in tuple(getattr(spec, "bindings", ()) or ())
            if isinstance(
                binding,
                (HttpRestBindingSpec, HttpStreamBindingSpec, SseBindingSpec),
            )
        )
        if not route_bindings and spec.expose_routes:
            route_bindings = tuple(
                _default_route_binding(spec, path, methods)
                for path, methods in _rest_bindings_for_spec(model, spec)
            )

        for binding in route_bindings:
            path = binding.path
            methods = tuple(str(method).upper() for method in binding.methods)
            route_key = (path, tuple(sorted(methods)), spec.alias)
            if route_key in existing_routes:
                continue

            _materialized_endpoint = _make_materialized_endpoint(
                spec.alias,
                spec.target,
                binding,
            )
            alias_ns = getattr(
                getattr(model, "schemas", SimpleNamespace()),
                spec.alias,
                SimpleNamespace(),
            )
            # For GET endpoints (list), expose request fields as query params
            is_get_only = methods == ("GET",)
            in_model = getattr(alias_ns, "in_", None)
            if is_get_only and spec.target == "list":
                from tigrbl_core.schema.builder import _build_list_params

                in_model = _build_list_params(model)
            query_schemas = None
            if (
                is_get_only
                and in_model is not None
                and hasattr(in_model, "model_fields")
            ):
                query_schemas = {}
                path_names = set(re.findall(r"\{([^}:]+)(?::[^}]+)?\}", path))
                for fname, finfo in in_model.model_fields.items():
                    if fname in path_names:
                        continue
                    qs: dict[str, Any] = {"type": "string"}
                    anno = finfo.annotation
                    if anno is int:
                        qs["type"] = "integer"
                    elif anno is bool:
                        qs["type"] = "boolean"
                    elif anno is float:
                        qs["type"] = "number"
                    # List/read filters are always optional query params
                    qs["required"] = False
                    query_schemas[fname] = qs

            model_router.add_route(
                path=path,
                endpoint=_materialized_endpoint,
                methods=list(methods),
                name=f"{model.__name__}.{spec.alias}",
                tags=[model.__name__],
                tigrbl_model=model,
                tigrbl_alias=spec.alias,
                tigrbl_binding=binding,
                tigrbl_exchange=spec.exchange,
                tigrbl_tx_scope=spec.tx_scope,
                request_model=None if is_get_only else getattr(alias_ns, "in_", None),
                response_model=getattr(alias_ns, "out", None),
                query_param_schemas=query_schemas,
                include_in_schema=True,
                status_code=201 if spec.target == "create" else None,
            )
            existing_routes.add(route_key)


def rebind(
    model: type,
    *,
    router: Any | None = None,
    changed_keys: Optional[Set[MappingKey]] = None,
) -> Tuple[OpSpec, ...]:
    return bind(model, router=router, only_keys=changed_keys)


__all__ = ["bind", "rebind", "_materialize_handlers"]
