import pytest

from tigrbl_core._spec.serialization import JsonCodecSpec
from tigrbl_core._spec.framing.application.binding import JsonRpcFramingSpec
from tigrbl_codecs import link_codec
from tigrbl_framing import link_record


def test_orjson_provider_is_explicit_and_composes_with_rpc():
    pytest.importorskip("orjson")
    linked = link_record(JsonRpcFramingSpec().record(provider="orjson"))
    envelope = {"jsonrpc": "2.0", "method": "echo", "params": {"word": "caf\u00e9"}, "id": 3}
    assert linked.bind_message_reader()(linked.encode(envelope)) == envelope
    assert link_codec(JsonCodecSpec()).encode(2**80) == str(2**80).encode()
    codec = link_codec(JsonCodecSpec(provider="orjson"))
    assert codec.encode(float("nan")) == b"null"
    with pytest.raises(TypeError):
        codec.encode(2**80)
    with pytest.raises(ValueError):
        link_codec(JsonCodecSpec(provider="orjson", ensure_ascii=True))
    with pytest.raises(ValueError):
        codec.decode(b"{broken")


def test_json_rejects_unregistered_provider():
    with pytest.raises(ValueError):
        JsonCodecSpec(provider="invalid")
