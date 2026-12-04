import pytest

from tigrbl_core._spec.binding_spec import JsonRpcFramingSpec, NdjsonFramingSpec, WsBindingSpec


def test_wsbindingspec_framing_contract() -> None:
    assert WsBindingSpec(proto="ws", path="/socket").framing.kind == "text"
    assert (
        WsBindingSpec(
            proto="ws",
            path="/rpc",
            framing=JsonRpcFramingSpec(),
            subprotocols=("jsonrpc",),
        ).framing.kind
        == "jsonrpc"
    )

    with pytest.raises(ValueError, match="conflicts with subprotocols"):
        WsBindingSpec(proto="ws", path="/ndjson", framing=NdjsonFramingSpec(), subprotocols=("jsonrpc",))
