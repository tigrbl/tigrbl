from importlib import import_module

import pytest

from tigrbl_core._spec import framing as specs
from tigrbl_framing import (
    Framer,
    link_byte_framing,
    link_framing,
    provider_for,
    encode_multipart,
    decode_multipart,
    encode_sse_event,
)


@pytest.mark.parametrize(
    ("spec", "kind", "wire"),
    [
        (specs.DatagramFramingSpec(), "datagram", b"abc"),
        (specs.WholeMessageFramingSpec(), "whole_message", b"abc"),
        (specs.StreamRecordFramingSpec(), "stream", b"abc"),
        (specs.DelimiterFramingSpec(b"\r\n"), "delimiter", b"abc\r\n"),
        (specs.LengthPrefixedFramingSpec(), "length_prefixed", b"\0\0\0\3abc"),
        (specs.LengthPrefixedFramingSpec(2, "little"), "length_prefixed", b"\3\0abc"),
        (specs.FixedSizeFramingSpec(3), "fixed_size", b"abc"),
        (specs.VarintLengthFramingSpec(), "varint_length", b"\3abc"),
        (specs.VarintLengthFramingSpec("quic"), "varint_length", b"\3abc"),
    ],
)
def test_standalone_and_facade_agree(spec, kind, wire):
    provider = import_module("tigrbl_framing_" + kind)
    assert provider_for(spec) is provider
    linked = link_framing(spec)
    assert linked.capabilities.kind == kind
    assert linked == provider.link(spec)
    assert linked.new_framer().frame(b"abc") == Framer(spec).frame(b"abc") == wire
    assert Framer(spec).feed(wire) == [b"abc"]
    a, b = linked.new_framer(), linked.new_framer()
    assert a is not b
    if linked.capabilities.incremental:
        assert a.feed(wire[:-1]) == []
        assert a.remainder == wire[:-1]
        assert b.feed(wire * 2) == [b"abc", b"abc"]
        assert a.feed(wire[-1:]) == [b"abc"]
        assert a.feed(wire[:1]) == []
        with pytest.raises(ValueError, match="incomplete"):
            a.finish()
        assert not a.remainder
    else:
        assert a.feed(b"") == [b""]
        assert a.feed(wire * 2) == [wire * 2]
    assert b.finish() == []


@pytest.mark.parametrize(
    ("dialect", "prefix"), [("quic", b"\x40\x80"), ("uleb128", b"\x80\x01")]
)
def test_varint_vectors_and_overflow_cleanup(dialect, prefix):
    reader = Framer(specs.VarintLengthFramingSpec(dialect), 128)
    assert reader.frame(b"x" * 128) == prefix + b"x" * 128
    assert reader.feed(prefix[:1]) == []
    with pytest.raises(ValueError, match="maximum size"):
        reader.feed(bytes([prefix[1] + 1]))
    assert reader.remainder == b""


def test_limits_and_unknown_providers_fail_at_link_or_before_buffering_payload():
    assert Framer(specs.LengthPrefixedFramingSpec(width=1)).limit == 255
    with pytest.raises(ValueError, match="maximum size"):
        link_byte_framing(specs.FixedSizeFramingSpec(4), 3)
    with pytest.raises(ValueError, match="target"):
        link_framing(specs.DatagramFramingSpec(), target="native")
    with pytest.raises(ValueError, match="unsupported framing spec"):
        link_framing(object())
    reader = Framer(specs.DelimiterFramingSpec(b"\r\n"), 3)
    assert reader.feed(b"abc\r") == []
    assert reader.feed(b"\n") == [b"abc"]
    with pytest.raises(ValueError):
        reader.feed(b"longer")
    assert reader.remainder == b""


def test_multipart_link_preserves_order_and_binary_content():
    linked = link_framing(specs.MultipartFramingSpec("AaB03x"))
    parts = [
        {"name": "a", "content": "first"},
        {"name": "a", "filename": "a;b.bin", "content": b"\x00\xff\r\n "},
    ]
    message = linked.encode({"parts": parts})
    assert message == encode_multipart({"boundary": "AaB03x", "parts": parts})
    assert linked.decode(message) == decode_multipart(message)
    assert [p["content"] for p in linked.decode(message)["parts"]] == [
        b"first",
        b"\x00\xff\r\n ",
    ]
    assert linked.decode(message)["parts"][1]["filename"] == "a;b.bin"
    assert link_framing(specs.MultipartFormDataFramingSpec()).decode(
        message
    ) == linked.decode(message)
    with pytest.raises(ValueError, match="conflicting"):
        linked.encode({"boundary": "another", "parts": parts})
    with pytest.raises(ValueError, match="conflicting"):
        linked.decode(encode_multipart({"boundary": "another", "parts": parts}))
    with pytest.raises(ValueError, match="multipart adapter"):
        Framer(specs.MultipartFramingSpec("A"))


def test_structured_adapters():
    lines = link_framing(specs.NdjsonFramingSpec())
    assert lines.encode([1, 2]) == b"1\n2\n"
    assert lines.decode(b"1\r\n2\n") == [1, 2]
    with pytest.raises(ValueError):
        lines.decode(b"1\n\n")
    events = link_framing(specs.SseFramingSpec())
    assert events.decode is None and not events.capabilities.supports_decode
    assert events.encode({"data": "hello"}) == b"data: hello\n\n"
    assert encode_sse_event({"data": "a\nb"}) == b"data: a\ndata: b\n\n"


def test_app_frame_provider_limits_and_incremental_readers():
    plan = link_framing(specs.AppFrameFramingSpec(3))
    wire = plan.encode({"kind": 7, "payload": b"abc"})
    assert wire == b"\1\7\0\0\0\0\0\3abc"
    reader = plan.new_decoder()
    assert list(reader.feed(wire[:6])) == []
    assert list(plan.new_decoder().feed(wire)) == [plan.decode(wire)]
    assert list(reader.feed(wire[6:])) == [plan.decode(wire)]
    with pytest.raises(ValueError, match="limit"):
        plan.encode({"kind": 1, "payload": b"abcd"})
