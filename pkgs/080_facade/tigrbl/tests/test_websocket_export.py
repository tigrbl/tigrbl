from tigrbl_atoms.atoms.session.websocket import WebSocket


def test_concrete_websocket_export_is_atom_adapter():
    from tigrbl_concrete._concrete._websocket import WebSocket as ConcreteWebSocket

    assert ConcreteWebSocket is WebSocket


def test_http_and_record_stream_framing_have_distinct_public_names():
    from tigrbl import StreamFramingSpec, StreamRecordFramingSpec, RecordFramingSpec
    from tigrbl_core._spec import HttpStreamBindingSpec

    binding = HttpStreamBindingSpec(proto="http.stream", path="/feed")
    assert isinstance(binding.framing, StreamFramingSpec)
    assert isinstance(StreamRecordFramingSpec(), RecordFramingSpec)
