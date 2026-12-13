from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest


PKGS_ROOT = Path(__file__).resolve().parents[4]
CODEC_PATH = (
    PKGS_ROOT
    / "040_atoms"
    / "tigrbl_atoms"
    / "tigrbl_atoms"
    / "atoms"
    / "framing"
    / "codec.py"
)
DEPRECATED_TRANSPORT_MODULE_PREFIXES = (
    "tigrbl.transport",
    "tigrbl_concrete.transport",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.add(node.module)
    return imports


def test_jsonrpc_frame_codec_does_not_import_deprecated_transport_modules() -> None:
    imports = _imported_modules(CODEC_PATH)

    assert not {
        module
        for module in imports
        if module.startswith(DEPRECATED_TRANSPORT_MODULE_PREFIXES)
    }
    assert "tigrbl_concrete.schema.jsonrpc" not in imports
    assert "tigrbl.schema.jsonrpc" not in imports


def test_jsonrpc_frame_codec_runtime_does_not_load_transport_shims() -> None:
    for module_name in tuple(sys.modules):
        if module_name.startswith(DEPRECATED_TRANSPORT_MODULE_PREFIXES):
            sys.modules.pop(module_name)

    from tigrbl_atoms.atoms.framing.codec import decode_frame, encode_frame

    encoded = encode_frame(
        "jsonrpc",
        {"method": "items.list", "params": {"limit": 2}, "id": "req-1"},
    )

    assert encoded == (
        b'{"method":"items.list","params":{"limit":2},"id":"req-1","jsonrpc":"2.0"}'
    )
    assert decode_frame("jsonrpc", encoded) == {
        "method": "items.list",
        "params": {"limit": 2},
        "id": "req-1",
        "jsonrpc": "2.0",
    }
    assert not {
        module_name
        for module_name in sys.modules
        if module_name.startswith(DEPRECATED_TRANSPORT_MODULE_PREFIXES)
    }


def test_jsonrpc_frame_codec_is_authoritative_for_wire_validation() -> None:
    from tigrbl_atoms.atoms.framing.codec import decode_frame, encode_frame

    with pytest.raises(ValueError, match="invalid jsonrpc"):
        decode_frame("jsonrpc", json.dumps({"method": "items.list"}).encode("utf-8"))
    with pytest.raises(ValueError, match="invalid jsonrpc"):
        encode_frame(
            "jsonrpc",
            {"id": 1, "result": [], "error": {"code": -32600, "message": "bad"}},
        )


def test_jsonrpc_response_builders_are_owned_by_application_framing():
    import tigrbl_framing_jsonrpc as frames
    import tigrbl_protocols as facade
    from tigrbl_atoms.atoms.session import jsonrpc as session

    assert facade.result_response is session.result_response is frames.result_response
    assert facade.error_response is session.error_response is frames.error_response
    assert facade.prepare_jsonrpc is frames.prepare_jsonrpc
    assert facade.validate_jsonrpc is frames.validate_jsonrpc
    result = frames.result_response(None, 0)
    failure = frames.error_response(
        -32602, "Invalid params", "item-2", data={"field": "x"}
    )
    assert result == {"jsonrpc": "2.0", "result": None, "id": 0}
    assert failure == {
        "jsonrpc": "2.0",
        "id": "item-2",
        "error": {"code": -32602, "message": "Invalid params", "data": {"field": "x"}},
    }
    assert frames.validate_jsonrpc([result, failure]) == [result, failure]


def test_jsonrpc_error_data_presence_and_control_wire_order():
    from tigrbl_atoms.atoms.session.control_records import encode_control_reply
    from tigrbl_atoms.atoms.transport.asgi._asgi_jsonrpc import _jsonrpc_error_payload
    from tigrbl_framing_jsonrpc import error_envelope, error_response

    args = (-32603, "Internal error", None)
    assert _jsonrpc_error_payload(*args) == error_response(*args, data=None)
    assert "data" not in _jsonrpc_error_payload(*args)["error"]
    assert _jsonrpc_error_payload(*args, data=None)["error"]["data"] is None
    original = {"code": -32603, "message": "Internal error", "extra": 1}
    wrapped = error_envelope(original, "abc")
    assert wrapped["error"] == original and wrapped["error"] is not original
    wire = encode_control_reply(
        42, 0, lambda value: json.dumps(value, separators=(",", ":"))
    )
    assert wire == '{"jsonrpc":"2.0","id":0,"result":42}'


@pytest.mark.asyncio
async def test_http_batch_ingress_and_binding_parse_share_response_semantics():
    from types import SimpleNamespace

    from tigrbl_atoms.atoms.dispatch.binding_parse import AtomImpl
    from tigrbl_atoms.atoms.ingress.jsonrpc_batch import execute_batch

    async def app(scope, receive, send):
        item = json.loads((await receive())["body"])
        identity = scope["state"]["_tigrbl_rpc_batch_item"]
        observed.append(identity)
        if "id" in item:
            await send({"type": "http.response.body", "body": b"42"})

    observed = []
    scope = {"type": "http", "path": "/rpc"}
    ctx = SimpleNamespace(
        app=app, raw=SimpleNamespace(scope=scope), temp={"identity": {"correlation_id": "parent"}}
    )
    batch = [
        {"jsonrpc": "2.0", "method": "notify"},
        {"jsonrpc": "2.0", "method": "answer", "id": 0},
        False,
    ]
    expected = [
        {"jsonrpc": "2.0", "result": 42, "id": 0},
        {
            "jsonrpc": "2.0",
            "error": {"code": -32600, "message": "Invalid Request"},
            "id": None,
        },
    ]
    assert await AtomImpl._execute_rpc_batch(ctx, batch) == expected
    assert await execute_batch(ctx, SimpleNamespace(raw_scope=scope), batch) == expected
    assert [item["rpc_item_index"] for item in observed] == [0, 1, 0, 1]
    assert observed[1]["rpc_id"] == observed[3]["rpc_id"] == 0
    assert observed[3]["correlation_id"] == ctx.temp["identity"]["correlation_id"]
    assert scope == {"type": "http", "path": "/rpc"}
