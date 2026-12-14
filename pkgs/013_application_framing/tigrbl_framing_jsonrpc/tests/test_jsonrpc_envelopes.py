"""The application frame has no carrier, codec or session dependencies."""

import ast
from pathlib import Path

import pytest
import tigrbl_framing_jsonrpc as provider


def test_envelope_provider_dependencies():
    source = Path(provider.__file__).read_text(encoding="utf-8")
    imports = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imports.update(name.name for name in node.names)
        if isinstance(node, ast.ImportFrom):
            imports.add(node.module)
    assert imports <= {"__future__", "collections.abc", "typing", "tigrbl_core._spec.framing"}


@pytest.mark.parametrize(
    "bad",
    [
        {"jsonrpc": "2.0", "id": True, "method": "echo"},
        {"jsonrpc": "2.0", "id": 7, "result": None, "error": {}},
        {"jsonrpc": "2.0", "id": 7, "error": {"code": False, "message": "invalid"}},
        {"jsonrpc": "1.0", "method": "echo"},
        [],
    ],
)
def test_reject_invalid_envelopes(bad):
    with pytest.raises(ValueError):
        provider.validate_jsonrpc(bad)
    with pytest.raises(ValueError):
        provider.prepare_jsonrpc(bad)


@pytest.mark.parametrize("key", [0, None, "", "abc"])
def test_invocation_preserves_correlation_and_distinguishes_omitted_id(key):
    from tigrbl_core._spec.framing import JsonRpcFramingSpec

    frame = provider.link(JsonRpcFramingSpec()).invocation
    message = {"jsonrpc": "2.0", "method": "echo", "params": [1]}
    assert frame.selector(message) == "echo"
    assert frame.payload(message) == [1]
    assert not frame.expects_reply(message)
    message["id"] = key
    assert frame.expects_reply(message)
    assert frame.correlation(message) == key
    assert frame.failure("unresolved", message)["error"]["code"] == -32601
    assert frame.batch([message]) == [message]
    assert frame.batch(message) is None
    with pytest.raises(ValueError):
        frame.payload(dict(message, params=42))
