import pytest

from tigrbl_core._spec.binding_spec import NdjsonFramingSpec, WsBindingSpec


def test_ws_ndjson_fail_closed_contract() -> None:
    with pytest.raises(ValueError, match="conflicts with subprotocols"):
        WsBindingSpec(proto="ws", path="/ndjson", framing=NdjsonFramingSpec(), subprotocols=("jsonrpc",))

    with pytest.raises(ValueError, match="conflicts with subprotocols"):
        WsBindingSpec(proto="wss", path="/ndjson", framing=NdjsonFramingSpec(), subprotocols=("jsonrpc",))
