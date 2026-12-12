from dataclasses import replace

import pytest

from tigrbl_core._spec.framing import (
    MultipartFramingSpec,
    MultipartLimitsSpec,
    MultipartPartSpec,
    MultipartFormDataFramingSpec,
)
from tigrbl_core._spec.serialization import (
    BytesCodecSpec,
    CodecSpec,
    JsonCodecSpec,
    TextCodecSpec,
    MessagePackCodecSpec,
    CborCodecSpec,
)
from tigrbl_framing_multipart import link, decode_form, decode_multipart


def example():
    child = MultipartFramingSpec(
        "Sub",
        media_type="multipart/mixed",
        parts=(
            MultipartPartSpec("text", TextCodecSpec()),
            MultipartPartSpec("data", BytesCodecSpec()),
        ),
    )
    spec = MultipartFramingSpec(
        "Outer",
        parts=(
            MultipartPartSpec("meta", JsonCodecSpec(), content_type="application/json"),
            MultipartPartSpec("bundle", multipart=child),
        ),
    )
    parts = [
        {"name": "meta", "content": {"id": 7}},
        {
            "name": "bundle",
            "parts": [
                {"name": "text", "content": "caf\u00e9"},
                {
                    "name": "data",
                    "filename": "file.bin",
                    "content": b"\x00\xff\r\n--SubX\r\n--Outer--X\r\n ",
                },
            ],
        },
        {"name": "meta", "content": [1, 2]},
        {
            "name": "raw",
            "headers": {"content-type": "application/json"},
            "content": b"{}",
        },
    ]
    return spec, parts


def test_all_split_points_and_bytewise_nested_roundtrip():
    spec, parts = example()
    assert spec.from_json(spec.to_json()) == spec
    plan = link(spec)
    assert plan.capabilities.incremental
    wire = plan.encode({"parts": parts})
    body = wire["body"]
    expected = plan.decode(wire)["parts"]
    assert [p["name"] for p in expected] == ["meta", "bundle", "meta", "raw"]
    assert expected[0]["content"] == {"id": 7}
    assert expected[0]["headers"]["content-type"] == "application/json"
    assert expected[1]["parts"][0]["content"] == "caf\u00e9"
    assert expected[1]["parts"][1]["content"] == parts[1]["parts"][1]["content"]
    assert expected[2]["content"] == [1, 2]
    assert expected[3]["content"] == b"{}"
    assert plan.decode(plan.encode({"parts": expected}))["parts"] == expected
    for pos in range(len(body) + 1):
        reader = plan.new_decoder()
        assert (
            reader.feed(body[:pos]) + reader.feed(body[pos:]) + reader.finish()
            == expected
        )
    reader = plan.new_decoder()
    assert [
        p for byte in body for p in reader.feed(bytes([byte]))
    ] + reader.finish() == expected


def test_completed_parts_available_before_next_headers_and_isolated_readers():
    spec, parts = example()
    plan = link(spec)
    wire = plan.encode({"parts": parts})
    expected = plan.decode(wire)["parts"]
    pos = wire["body"].index(b"\r\n--Outer\r\n") + len(b"\r\n--Outer\r\n")
    one, two = plan.new_decoder(), plan.new_decoder()
    assert one.feed(wire["body"][:pos]) == expected[:1]
    assert two.feed(wire["body"], final=True) == expected
    assert one.feed(wire["body"][pos:], final=True) == expected[1:]
    with pytest.raises(ValueError, match="closed"):
        one.feed(b"")


def test_dynamic_and_legacy_boundaries_and_nested_forms():
    plan = link(
        MultipartFramingSpec(
            parts=(
                MultipartPartSpec(
                    "files",
                    multipart=MultipartFramingSpec(media_type="multipart/mixed"),
                ),
            )
        )
    )
    wire = plan.encode(
        {
            "parts": [
                {
                    "name": "files",
                    "parts": [
                        {"filename": "a.txt", "content": b"A"},
                        {"filename": "b.txt", "content": b"B"},
                    ],
                }
            ]
        }
    )
    decoder = plan.new_decoder(content_type=wire["content_type"])
    assert decoder.feed(wire["body"], final=True) == plan.decode(wire)["parts"]
    files = decode_form(wire["body"], wire["content_type"], upload=dict)["files"]
    assert [f["body"] for f in files] == [b"A", b"B"]
    legacy = link(MultipartFormDataFramingSpec())
    assert (
        legacy.new_decoder(content_type=wire["content_type"]).feed(
            wire["body"], final=True
        )
        == decode_multipart(wire)["parts"]
    )


def test_mime_fixture_without_trailing_crlf_and_quoted_boundary():
    wire = (
        b'Preamble\r\n--Mixed:1\r\nContent-Disposition: form-data; name="files"\r\n'
        b'Content-Type: multipart/mixed; boundary="inner"\r\n\r\n'
        b'--inner\r\nContent-Disposition: attachment; filename="a.dat"\r\n\r\n'
        b"123\r\n--inner--\r\n--Mixed:1--"
    )
    reader = link(MultipartFramingSpec()).new_decoder(
        content_type='multipart/form-data; boundary="Mixed:1"'
    )
    parts = reader.feed(wire) + reader.finish()
    assert parts[0]["parts"][0]["content"] == b"123"


def test_codec_resolution_only_at_link_time(monkeypatch):
    import tigrbl_framing_multipart.layout as layout

    calls = []
    resolve = layout.link_codec

    def count(spec):
        calls.append(spec.kind)
        return resolve(spec)

    monkeypatch.setattr(layout, "link_codec", count)
    spec, parts = example()
    plan = link(spec)
    assert sorted(calls) == ["bytes", "json", "text"]
    for _ in range(3):
        plan.decode(plan.encode({"parts": parts}))
    assert len(calls) == 3
    with pytest.raises(ValueError, match="unknown codec"):
        link(
            MultipartFramingSpec(parts=(MultipartPartSpec("x", CodecSpec("unknown")),))
        )


def test_optional_binary_codecs():
    pytest.importorskip("msgpack")
    pytest.importorskip("cbor2")
    pytest.importorskip("tigrbl_codec_msgpack")
    pytest.importorskip("tigrbl_codec_cbor")
    plan = link(
        MultipartFramingSpec(
            "Z",
            parts=(
                MultipartPartSpec("a", MessagePackCodecSpec()),
                MultipartPartSpec("b", CborCodecSpec()),
            ),
        )
    )
    values = [{"x": b"\x00\xff"}, [True, 1234]]
    wire = plan.encode(
        {"parts": [{"name": k, "content": v} for k, v in zip(("a", "b"), values)]}
    )
    assert [p["content"] for p in plan.decode(wire)["parts"]] == values


@pytest.mark.parametrize(
    "key,value,reason",
    [
        ("max_total_bytes", 100, "total"),
        ("max_header_bytes", 10, "header"),
        ("max_part_bytes", 6, "part byte"),
        ("max_parts", 3, "count"),
        ("max_depth", 1, "depth"),
    ],
)
def test_limits_on_both_paths(key, value, reason):
    spec, parts = example()
    wire = link(spec).encode({"parts": parts})
    limited = link(replace(spec, limits=MultipartLimitsSpec(**{key: value})))
    with pytest.raises(ValueError, match=reason):
        limited.encode({"parts": parts})
    reader = limited.new_decoder()
    with pytest.raises(ValueError, match=reason):
        for byte in wire["body"]:
            reader.feed(bytes([byte]))
        reader.finish()
    with pytest.raises(ValueError, match="closed"):
        reader.finish()


def test_per_part_limit_and_bad_codec_cleanup():
    spec = MultipartFramingSpec(
        "a", parts=(MultipartPartSpec("n", JsonCodecSpec(), max_bytes=2),)
    )
    plan = link(spec)
    raw = link(MultipartFramingSpec("a"))
    for value, reason in [(b"123", "part byte"), (b"??", "Expecting")]:
        reader = plan.new_decoder()
        with pytest.raises(ValueError, match=reason):
            reader.feed(
                raw.encode({"parts": [{"name": "n", "content": value}]})["body"]
            )
        with pytest.raises(ValueError, match="closed"):
            reader.feed(b"")
    with pytest.raises(ValueError, match="part byte"):
        plan.encode({"parts": [{"name": "n", "content": 123}]})


def test_incomplete_inner_and_outer_boundaries_and_abort():
    spec, parts = example()
    plan = link(spec)
    body = plan.encode({"parts": parts})["body"]
    for broken in (
        body[:-5],
        body.replace(b"--Sub--", b"--skip--"),
        b"",
        b"--Outer\r\nX",
    ):
        with pytest.raises(ValueError, match="incomplete"):
            plan.new_decoder().feed(broken, final=True)
    reader = plan.new_decoder()
    reader.feed(body[:35])
    reader.abort()
    with pytest.raises(ValueError, match="closed"):
        reader.finish()


def test_conflicts_and_invalid_headers():
    spec, parts = example()
    plan = link(spec)
    with pytest.raises(ValueError, match="conflicting"):
        plan.new_decoder(content_type="multipart/form-data; boundary=wrong")
    with pytest.raises(ValueError, match="media type"):
        plan.encode(
            {
                "parts": [
                    {
                        "name": "meta",
                        "headers": {"content-type": "text/plain"},
                        "content": 2,
                    }
                ]
            }
        )
    with pytest.raises(ValueError, match="header"):
        plan.encode({"parts": [{"name": "a\r\nInjected: true"}]})
    with pytest.raises(ValueError, match="collision"):
        plan.encode({"parts": [{"name": "file", "content": b"a\r\n--Outer--\r\nb"}]})
    with pytest.raises(ValueError, match="duplicate"):
        replace(spec, parts=spec.parts * 2)
    with pytest.raises(ValueError, match="leaf codec"):
        MultipartPartSpec("x", JsonCodecSpec(), multipart=spec)
    with pytest.raises(ValueError, match="reused"):
        link(replace(spec, parts=(MultipartPartSpec("x", multipart=spec),)))


@pytest.mark.asyncio
async def test_async_reader_releases_first_part_before_requesting_more_and_can_cancel():
    spec, parts = example()
    plan = link(spec)
    body = plan.encode({"parts": parts})["body"]
    marker = b"\r\n--Outer\r\n"
    pos = body.index(marker) + len(marker)
    consumed = []

    async def chunks():
        yield body[:pos]
        consumed.append(True)
        yield body[pos:]

    reader = plan.new_decoder()
    iterator = reader.iter_parts(chunks())
    assert (await anext(iterator))["content"] == {"id": 7}
    assert not consumed
    await iterator.aclose()
    with pytest.raises(ValueError, match="closed"):
        reader.feed(b"")
    assert len([p async for p in plan.new_decoder().iter_parts(chunks())]) == len(parts)


@pytest.mark.parametrize("transfer", ["base64", "quoted-printable"])
def test_transfer_encoding_round_trip(transfer):
    plan = link(MultipartFramingSpec("B"))
    raw = b"\0\x01\xffabc"
    wire = plan.encode(
        {
            "parts": [
                {
                    "name": "x",
                    "headers": {"content-transfer-encoding": transfer},
                    "content": raw,
                }
            ]
        }
    )
    assert plan.decode(wire)["parts"][0]["content"] == raw


def test_multiple_buffer_windows_and_boundary_inside_binary_region():
    plan = link(MultipartFramingSpec("test"))
    raw = b"a" * 65500 + b"\r\n--testX" + b"\x00" * 130000
    body = plan.encode({"parts": [{"name": "x", "content": raw}]})["body"]
    reader = plan.new_decoder()
    assert reader.feed(memoryview(body), final=True)[0]["content"] == raw
