"""Factories for unbound built-in operation declarations."""

from tigrbl_core._spec.engine_spec import EngineCfg
from tigrbl_core._spec.op_spec import TargetOp, builtin_op_arity

from ._concrete._op import Op


def _make_builtin_op(target: TargetOp, alias: str, **options) -> Op:
    options.setdefault("arity", builtin_op_arity(target))
    return Op.make(alias=alias, target=target, **options)


# OLTP
def create(
    *,
    alias: str = "create",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("create", alias, engine=engine, engine_name=engine_name)


def read(
    *,
    alias: str = "read",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("read", alias, engine=engine, engine_name=engine_name)


def update(
    *,
    alias: str = "update",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("update", alias, engine=engine, engine_name=engine_name)


def replace(
    *,
    alias: str = "replace",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("replace", alias, engine=engine, engine_name=engine_name)


def merge(
    *,
    alias: str = "merge",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("merge", alias, engine=engine, engine_name=engine_name)


def delete(
    *,
    alias: str = "delete",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("delete", alias, engine=engine, engine_name=engine_name)


def list(
    *,
    alias: str = "list",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("list", alias, engine=engine, engine_name=engine_name)


def clear(
    *,
    alias: str = "clear",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("clear", alias, engine=engine, engine_name=engine_name)


def count(
    *,
    alias: str = "count",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("count", alias, engine=engine, engine_name=engine_name)


def exists(
    *,
    alias: str = "exists",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("exists", alias, engine=engine, engine_name=engine_name)


# Bulk OLTP
def bulk_create(
    *,
    alias: str = "bulk_create",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "bulk_create", alias, engine=engine, engine_name=engine_name
    )


def bulk_update(
    *,
    alias: str = "bulk_update",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "bulk_update", alias, engine=engine, engine_name=engine_name
    )


def bulk_replace(
    *,
    alias: str = "bulk_replace",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "bulk_replace", alias, engine=engine, engine_name=engine_name
    )


def bulk_merge(
    *,
    alias: str = "bulk_merge",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("bulk_merge", alias, engine=engine, engine_name=engine_name)


def bulk_delete(
    *,
    alias: str = "bulk_delete",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "bulk_delete", alias, engine=engine, engine_name=engine_name
    )


# OLAP
def aggregate(
    *,
    alias: str = "aggregate",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("aggregate", alias, engine=engine, engine_name=engine_name)


def group_by(
    *,
    alias: str = "group_by",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("group_by", alias, engine=engine, engine_name=engine_name)


# Realtime
def publish(
    *,
    alias: str = "publish",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("publish", alias, engine=engine, engine_name=engine_name)


def subscribe(
    *,
    alias: str = "subscribe",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("subscribe", alias, engine=engine, engine_name=engine_name)


def tail(
    *,
    alias: str = "tail",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("tail", alias, engine=engine, engine_name=engine_name)


def upload(
    *,
    alias: str = "upload",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
    **options,
) -> Op:
    return _make_builtin_op(
        "upload",
        alias,
        engine=engine,
        engine_name=engine_name,
        **_transfer_options("upload", engine, engine_name, **options),
    )


def download(
    *,
    alias: str = "download",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
    **options,
) -> Op:
    return _make_builtin_op(
        "download",
        alias,
        engine=engine,
        engine_name=engine_name,
        **_transfer_options("download", engine, engine_name, **options),
    )


def _transfer_options(
    target,
    engine,
    engine_name,
    *,
    path=None,
    carriers=None,
    method=None,
    handler=None,
    transfer=None,
    bindings=(),
    **options,
):
    if not bindings and all(
        value is None
        for value in (path, handler, engine, engine_name, transfer, carriers, method)
    ):
        return options
    from tigrbl_core._spec import TransferSpec
    from ._mapping.transfers import transfer_bindings

    policy = transfer or TransferSpec()
    if bindings and (path or carriers or method):
        raise ValueError("use bindings or a transfer path")
    if path is not None:
        bindings = transfer_bindings(target, path, carriers, method, policy)
    elif carriers is not None or method is not None:
        raise ValueError("carriers and method require a transfer path")
    if (
        handler is not None
        and policy.mode == "buffered"
        and (
            target != "download"
            or any(b.proto not in ("http.rest", "https.rest") for b in bindings)
        )
    ):
        raise ValueError("response buffering requires an HTTP-only download handler")
    if handler is None:
        options["engine_requirements"] = (
            *options.get("engine_requirements", ()),
            policy.requirement(target),
        )
    if not bindings:
        options.setdefault("arity", "member")
        options.setdefault("path_suffix", "/content")
    options.setdefault("expose_routes", not bindings)
    options.setdefault("expose_rpc", False)
    if (
        handler is None
        or engine is not None
        or engine_name is not None
        or getattr(handler, "__tigrbl_engine_ctx__", None) is not None
    ):
        options.setdefault(
            "tx_scope", "read_write" if target == "upload" else "read_only"
        )
        options.setdefault("requires_db", True)
    else:
        options.setdefault("persist", "skip")
        options.setdefault("tx_scope", "none")
        options.setdefault("requires_db", False)
    return dict(options, handler=handler, transfer=policy, bindings=bindings)


def append_chunk(
    *,
    alias: str = "append_chunk",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "append_chunk", alias, engine=engine, engine_name=engine_name
    )


def send_datagram(
    *,
    alias: str = "send_datagram",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "send_datagram", alias, engine=engine, engine_name=engine_name
    )


def checkpoint(
    *,
    alias: str = "checkpoint",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op("checkpoint", alias, engine=engine, engine_name=engine_name)


# WebTransport control
def open_bidi_stream(
    *,
    alias: str = "open_bidi_stream",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "open_bidi_stream", alias, engine=engine, engine_name=engine_name
    )


def open_unidi_stream(
    *,
    alias: str = "open_unidi_stream",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "open_unidi_stream", alias, engine=engine, engine_name=engine_name
    )


def close_stream(
    *,
    alias: str = "close_stream",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "close_stream", alias, engine=engine, engine_name=engine_name
    )


def close_session(
    *,
    alias: str = "close_session",
    engine: EngineCfg | None = None,
    engine_name: str | None = None,
) -> Op:
    return _make_builtin_op(
        "close_session", alias, engine=engine, engine_name=engine_name
    )


__all__ = [
    "aggregate",
    "append_chunk",
    "bulk_create",
    "bulk_delete",
    "bulk_merge",
    "bulk_replace",
    "bulk_update",
    "checkpoint",
    "clear",
    "close_session",
    "close_stream",
    "count",
    "create",
    "delete",
    "download",
    "exists",
    "group_by",
    "list",
    "merge",
    "open_bidi_stream",
    "open_unidi_stream",
    "publish",
    "read",
    "replace",
    "send_datagram",
    "subscribe",
    "tail",
    "update",
    "upload",
]
