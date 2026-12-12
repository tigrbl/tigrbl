"""Wire bytes from independent encoders, including fragmented and coalesced reads."""

import json
import os
import struct

import pytest
from tigrbl_atoms.atoms.framing.records import RecordPlan
from tigrbl_core import _spec as spec


def dependency(name):
    if os.getenv("TIGRBL_CONFORMANCE") == "1":
        return __import__(name, fromlist=["*"])
    return pytest.importorskip(name)


def vector(kind):
    value = {"count": 42}
    if kind == "jsonrpc":
        value = {"jsonrpc": "2.0", "method": "ping", "id": 42}
        return (
            spec.JsonRpcCodecSpec(),
            value,
            json.dumps(value, separators=(",", ":")).encode(),
        )
    if kind == "json":
        return (
            spec.JsonCodecSpec(),
            value,
            json.dumps(value, separators=(",", ":")).encode(),
        )
    if kind == "text":
        return spec.TextCodecSpec(), "a\u03bb", "a\u03bb".encode()
    if kind == "bytes":
        return spec.BytesCodecSpec(), b"\x00\xff", b"\x00\xff"
    if kind == "fixed":
        dependency("tigrbl_codec_fixed")
        return (
            spec.FixedLayoutCodecSpec(
                fields=(spec.FixedLayoutFieldSpec("count", "uint32"),)
            ),
            value,
            struct.pack(">I", 42),
        )
    if kind == "protobuf":
        dependency("tigrbl_codec_protobuf")
        desc = dependency("google.protobuf.descriptor_pb2").FileDescriptorSet()
        file = desc.file.add(name="wire.proto", package="wire")
        file.message_type.add(name="Item").field.add(
            name="count", number=1, type=5, label=1
        )
        return (
            spec.ProtobufCodecSpec(
                descriptor_set=desc.SerializeToString(), message="wire.Item"
            ),
            value,
            b"\x08*",
        )
    if kind == "msgpack":
        dependency("tigrbl_codec_msgpack")
        return spec.MessagePackCodecSpec(), value, dependency("msgpack").packb(value)
    dependency("tigrbl_codec_cbor")
    return spec.CborCodecSpec(), value, dependency("cbor2").dumps(value)


@pytest.mark.parametrize(
    "kind", ["json", "jsonrpc", "bytes", "text", "fixed", "protobuf", "msgpack", "cbor"]
)
@pytest.mark.parametrize(
    "frame", ["message", "datagram", "length", "varint", "quic", "fixed", "delimiter"]
)
def test_wire(kind, frame):
    codec, value, body = vector(kind)
    size = len(body)
    assert size < 64
    framing, wire = {
        "message": (spec.WholeMessageFramingSpec(), body),
        "datagram": (spec.DatagramFramingSpec(), body),
        "length": (spec.LengthPrefixedFramingSpec(), struct.pack(">I", size) + body),
        "varint": (spec.VarintLengthFramingSpec(), bytes([size]) + body),
        "quic": (spec.VarintLengthFramingSpec("quic"), bytes([size]) + body),
        "fixed": (spec.FixedSizeFramingSpec(size), body),
        "delimiter": (spec.DelimiterFramingSpec(b"\r\n"), body + b"\r\n"),
    }[frame]
    plan = RecordPlan.link(spec.RecordSpec(codec, framing))
    assert plan.encode(value) == wire

    def normalize(items):
        return (
            [{"count": item.count} for item in items] if kind == "protobuf" else items
        )

    if frame in ("message", "datagram"):
        assert normalize(plan.reader().feed(wire, final=True)) == [value]
        return
    for cut in range(len(wire) + 1):
        reader = plan.reader()
        items = reader.feed(wire[:cut]) + reader.feed(wire[cut:] + wire, final=True)
        assert normalize(items) == [value, value]
    with pytest.raises(ValueError):
        plan.reader().feed(wire[:-1], final=True)


def test_raw_stream_memory_and_reset():
    from tigrbl_atoms.atoms.session.webtransport_session_plan import (
        WebTransportSessionPlan,
    )

    plan = WebTransportSessionPlan(lane_defaults={"bidi_stream": "bytes"})

    def chunk(stream, data, more=True):
        plan.project_receive(
            {
                "type": "webtransport.stream.receive",
                "stream_id": str(stream),
                "data": data,
                "more": more,
            }
        )

    for i in range(32):
        chunk(i, bytes([i]) * 1024)
    assert plan.buffered == 32768
    plan.project_receive({"type": "webtransport.stream.reset", "stream_id": "0"})
    assert plan.buffered == 31744
    plan.pending.popleft()
    for i in reversed(range(1, 32)):
        chunk(i, b"!", False)
        assert plan.pending.popleft()["data"] == bytes([i]) * 1024 + b"!"
    assert not plan.buffered
    chunk(42, b"x" * (3 * 1024 * 1024))
    with pytest.raises(ValueError, match="limit"):
        chunk(43, b"y")
    plan.close()
    assert not plan.partial and not plan.buffered and not plan.pending


def test_multipart_mime_interop():
    from email import policy
    from email.parser import BytesParser
    from email.message import EmailMessage
    from tigrbl_framing_multipart import link
    from tigrbl_core._spec.framing import MultipartFramingSpec, MultipartPartSpec

    def part(name, payload, content_type):
        message = EmailMessage(policy=policy.SMTP)
        message["Content-Disposition"] = f'form-data; name="{name}"'
        message["Content-Type"] = content_type
        message.set_payload(payload)
        return message

    message = EmailMessage(policy=policy.SMTP)
    message["Content-Type"] = 'multipart/form-data; boundary="outer"'
    message.attach(part("meta", b'{"id":7}', "application/json"))
    child = part("bundle", None, 'multipart/mixed; boundary="inner"')
    child.attach(part("data", b"\x00\xff", "application/octet-stream"))
    message.attach(child)
    nested = MultipartFramingSpec(
        "inner",
        media_type="multipart/mixed",
        parts=(MultipartPartSpec("data", spec.BytesCodecSpec()),),
    )
    plan = link(
        MultipartFramingSpec(
            "outer",
            parts=(
                MultipartPartSpec(
                    "meta", spec.JsonCodecSpec(), content_type="application/json"
                ),
                MultipartPartSpec("bundle", multipart=nested),
            ),
        )
    )
    wire = message.as_bytes().split(b"\r\n\r\n", 1)[1]
    reader = plan.new_decoder()
    parts = [p for byte in wire for p in reader.feed(bytes([byte]))] + reader.finish()
    assert parts[0]["content"] == {"id": 7}
    assert parts[1]["parts"][0]["content"] == b"\x00\xff"
    encoded = plan.encode({"parts": parts})
    mime = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: "
        + encoded["content_type"].encode()
        + b"\r\n\r\n"
        + encoded["body"]
    )
    assert not mime.defects
    assert json.loads(mime.get_payload(0).get_payload(decode=True)) == {"id": 7}
    assert mime.get_payload(1).get_payload(0).get_payload(decode=True) == b"\x00\xff"
