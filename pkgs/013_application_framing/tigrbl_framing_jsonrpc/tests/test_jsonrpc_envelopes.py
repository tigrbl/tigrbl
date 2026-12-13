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
