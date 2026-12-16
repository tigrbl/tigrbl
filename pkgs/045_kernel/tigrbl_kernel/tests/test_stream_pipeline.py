import pytest
from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    BindingCapabilities,
    BufferSpec,
    BytesCodecSpec,
    ContainerSpec,
    LengthPrefixedFramingSpec,
    ProtocolSessionSpec,
    ProtocolStreamSpec,
    RecordSpec,
    StreamFactorySpec,
    StreamPipelineSpec,
    TextCodecSpec,
    WebTransportBindingSpec,
    ZstdCodecSpec,
)
from tigrbl_kernel.application_protocol import link_session
from tigrbl_kernel.stream_factory import StreamFactories
from tigrbl_ops_stream import StreamOperations


def session(spec):
    stream = ProtocolStreamSpec(
        "work",
        "bidirectional",
        RecordSpec(BytesCodecSpec(), LengthPrefixedFramingSpec()),
        pipeline=spec,
    )
    factory = StreamFactorySpec(stream, "client", "per_track", max_concurrent=2)
    proto = ApplicationProtocolSpec(
        "example", "1", session=ProtocolSessionSpec((factory,))
    )
    caps = BindingCapabilities(("webtransport",), ("client:bidirectional",), 1200, True)
    plan = link_session(WebTransportBindingSpec(protocol=proto), caps).select(())
    state = StreamFactories(plan)
    ops = StreamOperations(state, clock=lambda: 0)
    for sid in (0, 4):
        ops.create_stream(str(sid), "work", str(sid), initiator="client")
        ops.accept_stream(str(sid), sid)
    return ops


def test_pipeline_schema_roundtrip():
    from tigrbl_spec.schema import validate_payload, with_identity

    spec = StreamPipelineSpec(TextCodecSpec(), ContainerSpec("zip"), BufferSpec())
    validate_payload(
        "StreamPipelineSpec", with_identity("StreamPipelineSpec", spec.to_dict())
    )
    assert StreamPipelineSpec.from_json(spec.to_json()) == spec


def test_isolation_split_utf8_fin_and_abort():
    ops = session(StreamPipelineSpec(TextCodecSpec(), buffer=BufferSpec()))
    frame = ops.factories.plan.records["work"].encode
    assert ops.read_stream(0, frame(b"\xe2")) == []
    assert ops.read_stream(4, frame(b"other"), final=True) == ["other"]
    assert ops.read_stream(0, frame(b"\x82\xac")) == ["€"]
    assert ops.write_stream(4, "ok") == frame(b"ok")
    ops.finish_stream(4)
    assert 4 not in ops.factories.active
    with pytest.raises(UnicodeError):
        ops.read_stream(0, frame(b"\xe2"), final=True)
    assert not ops.factories.active


def test_zip_drains_before_fin_and_returns_multiple_values():
    ops = session(StreamPipelineSpec(TextCodecSpec(), ContainerSpec("zip")))
    for item in ("first", "second"):
        assert ops.write_stream(0, item) == b""
    assert ops.flush_stream(0) == b""
    wire = ops.finish_stream(0)["data"]
    assert ops.read_stream(4, wire[:4]) == []
    assert ops.read_stream(4, wire[4:], final=True) == ["first", "second"]


def test_zstd_blocks_flush_finish():
    pytest.importorskip("zstandard")
    ops = session(StreamPipelineSpec(ZstdCodecSpec(3)))
    data = ops.write_stream(0, b"abcdefg")
    assert ops.read_stream(4, data) == [b"abc", b"def"]
    assert ops.read_stream(4, ops.flush_stream(0)) == [b"g"]
    assert ops.write_stream(0, b"hi") == b""
    assert ops.read_stream(4, ops.finish_stream(0)["data"], final=True) == [b"hi"]


def test_link_errors_are_early():
    with pytest.raises(ValueError, match="unknown container"):
        session(StreamPipelineSpec(container=ContainerSpec("unsupported")))


def test_pass_through_and_fifo_limit():
    ops = session(
        StreamPipelineSpec(
            container=ContainerSpec("webm"), buffer=BufferSpec("fifo", 1, 4)
        )
    )
    init = bytes.fromhex("1a45dfa3")
    wire = ops.write_stream(0, init)
    assert ops.read_stream(0, wire) == [init]
    assert ops.read_stream(4, wire + wire) == [init, init]
    with pytest.raises(ValueError):
        ops.read_stream(4, ops.write_stream(0, b"12345"))
    assert 4 not in ops.factories.active
