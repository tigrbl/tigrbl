"""Compatibility imports for length-prefixed control records."""

from warnings import warn

from . import jsonrpc_records


def __getattr__(name):
    target = "JsonRpcRecordDecoder" if name == "WebTransportRecordDecoder" else name
    if target not in (*jsonrpc_records.__all__, "bind_jsonrpc_writer"):
        raise AttributeError(name)
    warn(
        f"Import {target} from tigrbl_atoms.atoms.framing.jsonrpc_records "
        "instead of webtransport_records.",
        DeprecationWarning,
        stacklevel=2,
    )
    return getattr(jsonrpc_records, target)
