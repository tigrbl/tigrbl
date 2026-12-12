"""Built-in operation declarations exported by the Tigrbl facade."""

# Internal protocol declarations are explicit helpers, outside the TargetOp list.
from tigrbl_ops_control import operation as _control
from tigrbl_ops_stream import operation as _stream
from tigrbl_concrete._concrete._op import Op as _Op

from tigrbl_concrete.ops import (
    aggregate,
    append_chunk,
    bulk_create,
    bulk_delete,
    bulk_merge,
    bulk_replace,
    bulk_update,
    checkpoint,
    clear,
    close_session,
    close_stream,
    count,
    create,
    delete,
    download,
    exists,
    group_by,
    list,
    merge,
    open_bidi_stream,
    open_unidi_stream,
    publish,
    read,
    replace,
    send_datagram,
    subscribe,
    tail,
    update,
    upload,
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


def _internal(spec):
    return _Op.make(
        alias=spec.alias,
        target=spec.target,
        handler=spec.handler,
        hooks=spec.hooks,
        persist=spec.persist,
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
    )


def control(name, *, hooks=()):
    """Declare a hookable application control operation."""
    return _internal(_control(name, hooks=hooks))


def stream(name, *, hooks=()):
    """Declare an internal stream management operation."""
    return _internal(_stream(name, hooks=hooks))
