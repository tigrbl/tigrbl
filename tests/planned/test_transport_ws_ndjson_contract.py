from tigrbl_core._spec.binding_spec import NdjsonFramingSpec, WsBindingSpec


def test_transport_ws_ndjson_contract() -> None:
    binding = WsBindingSpec(proto="ws", path="/ndjson", framing=NdjsonFramingSpec())
    assert binding.framing.kind == "ndjson"
    assert binding.subprotocols == ("ndjson",)
