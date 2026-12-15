"""Factories for unbound built-in operation declarations."""

from tigrbl_core._spec.op_spec import TargetOp, builtin_op_arity

from ._concrete._op import Op


def _make_builtin_op(target: TargetOp, alias: str, **options) -> Op:
    options.setdefault("arity", builtin_op_arity(target))
    return Op.make(alias=alias, target=target, **options)


# OLTP
def create(*, alias: str = "create") -> Op:
    return _make_builtin_op("create", alias)


def read(*, alias: str = "read") -> Op:
    return _make_builtin_op("read", alias)


def update(*, alias: str = "update") -> Op:
    return _make_builtin_op("update", alias)


def replace(*, alias: str = "replace") -> Op:
    return _make_builtin_op("replace", alias)


def merge(*, alias: str = "merge") -> Op:
    return _make_builtin_op("merge", alias)


def delete(*, alias: str = "delete") -> Op:
    return _make_builtin_op("delete", alias)


def list(*, alias: str = "list") -> Op:
    return _make_builtin_op("list", alias)


def clear(*, alias: str = "clear") -> Op:
    return _make_builtin_op("clear", alias)


def count(*, alias: str = "count") -> Op:
    return _make_builtin_op("count", alias)


def exists(*, alias: str = "exists") -> Op:
    return _make_builtin_op("exists", alias)


# Bulk OLTP
def bulk_create(*, alias: str = "bulk_create") -> Op:
    return _make_builtin_op("bulk_create", alias)


def bulk_update(*, alias: str = "bulk_update") -> Op:
    return _make_builtin_op("bulk_update", alias)


def bulk_replace(*, alias: str = "bulk_replace") -> Op:
    return _make_builtin_op("bulk_replace", alias)


def bulk_merge(*, alias: str = "bulk_merge") -> Op:
    return _make_builtin_op("bulk_merge", alias)


def bulk_delete(*, alias: str = "bulk_delete") -> Op:
    return _make_builtin_op("bulk_delete", alias)


# OLAP
def aggregate(*, alias: str = "aggregate") -> Op:
    return _make_builtin_op("aggregate", alias)


def group_by(*, alias: str = "group_by") -> Op:
    return _make_builtin_op("group_by", alias)


# Realtime
def publish(*, alias: str = "publish") -> Op:
    return _make_builtin_op("publish", alias)


def subscribe(*, alias: str = "subscribe") -> Op:
    return _make_builtin_op("subscribe", alias)


def tail(*, alias: str = "tail") -> Op:
    return _make_builtin_op("tail", alias)


def upload(*, alias: str = "upload", **options) -> Op:
    return _make_builtin_op("upload", alias, **_transfer_options("upload", **options))


def download(*, alias: str = "download", **options) -> Op:
    return _make_builtin_op(
        "download", alias, **_transfer_options("download", **options)
    )


def _transfer_options(
    target,
    *,
    path=None,
    carriers=None,
    method=None,
    handler=None,
    storage=None,
    transfer=None,
    bindings=(),
    **options,
):
    if not bindings and all(
        value is None for value in (path, handler, storage, transfer, carriers, method)
    ):
        return options
    from tigrbl_core._spec import TransferSpec
    from ._mapping.transfers import transfer_bindings

    policy = transfer or TransferSpec()
    if (storage is None) == (handler is None):
        raise ValueError("provide one transfer handler or storage engine")
    if bindings and (path or carriers or method):
        raise ValueError("use bindings or a transfer path")
    if path is not None:
        bindings = transfer_bindings(target, path, carriers, method, policy)
    elif carriers is not None or method is not None:
        raise ValueError("carriers and method require a transfer path")
    if policy.mode == "buffered" and (
        target != "download"
        or storage is not None
        or any(b.proto not in ("http.rest", "https.rest") for b in bindings)
    ):
        raise ValueError("response buffering requires an HTTP-only download handler")
    if storage is not None:
        options["extra"] = {**options.get("extra", {}), "transfer_storage": storage}
    if not bindings:
        options.setdefault("arity", "member")
        options.setdefault("path_suffix", "/content")
    options.setdefault("expose_routes", not bindings)
    options.setdefault("expose_rpc", False)
    options.setdefault("persist", "skip")
    options.setdefault("tx_scope", "none")
    options.setdefault("requires_db", False)
    return dict(options, handler=handler, transfer=policy, bindings=bindings)


def append_chunk(*, alias: str = "append_chunk") -> Op:
    return _make_builtin_op("append_chunk", alias)


def send_datagram(*, alias: str = "send_datagram") -> Op:
    return _make_builtin_op("send_datagram", alias)


def checkpoint(*, alias: str = "checkpoint") -> Op:
    return _make_builtin_op("checkpoint", alias)


# WebTransport control
def open_bidi_stream(*, alias: str = "open_bidi_stream") -> Op:
    return _make_builtin_op("open_bidi_stream", alias)


def open_unidi_stream(*, alias: str = "open_unidi_stream") -> Op:
    return _make_builtin_op("open_unidi_stream", alias)


def close_stream(*, alias: str = "close_stream") -> Op:
    return _make_builtin_op("close_stream", alias)


def close_session(*, alias: str = "close_session") -> Op:
    return _make_builtin_op("close_session", alias)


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
