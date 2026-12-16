import pytest

from tigrbl_core import _spec as specs
from tigrbl_atoms.atoms.stream_pipeline import Chain
from tigrbl_kernel.stream_graph import link_graph
from tigrbl_kernel.stream_pipeline import link_pipeline
from tigrbl_framing import RecordPlan
from tigrbl_framing_media import MediaFrame, MediaFramingSpec
from tigrbl_containers import link_container
from tigrbl_codecs import link_stream_codec


def plan(pipeline, frame=None):
    return link_pipeline(
        RecordPlan.link(
            specs.RecordSpec(
                specs.BytesCodecSpec(),
                specs.LengthPrefixedFramingSpec(),
                application_frame=frame,
            )
        ),
        pipeline,
    )


@pytest.mark.parametrize(
    "pipeline",
    [
        specs.tar_gzip(),
        specs.StreamPipelineSpec(
            stages=(specs.ZipContainerSpec(), specs.Base64CodecSpec())
        ),
    ],
)
def test_archive_round_trip(pipeline):
    linked = plan(pipeline)
    wire = linked.writer().write([b"abc", b"", b"def"], "finish")
    reader = linked.reader()
    assert reader.feed(wire[:5]) + reader.feed(wire[5:], final=True) == [
        b"abc",
        b"",
        b"def",
    ]
    assert specs.StreamPipelineSpec.from_json(pipeline.to_json()) == pipeline


def test_media_replay():
    linked = plan(
        specs.StreamPipelineSpec(buffer=specs.RingBufferSpec()), MediaFramingSpec()
    )
    frame = MediaFrame("one", 1, 100, b"abc", keyframe=True)
    reader = linked.reader()
    assert reader.feed(linked.writer().write([frame])) == [frame]
    assert reader.buffer.entries[0].checkpoint


def test_pcm_byte_carry():
    codec = link_stream_codec(specs.PcmCodecSpec())
    (payload,) = codec.encoder().feed((-100, 200))
    dec = codec.decoder()
    assert not dec.feed(payload[:1])
    assert dec.feed(payload[1:]) == ((-100, 200),)
    dec.feed(b"x")
    with pytest.raises(ValueError):
        dec.finish()


def test_graph_reverse_fragments():
    node = specs.StreamStageSpec
    graph = link_graph(
        specs.StreamGraphSpec(
            (
                node("parts", specs.FragmentationSpec(20), ("text",)),
                node("text", specs.TextCodecSpec()),
            ),
            ("parts",),
        )
    )
    chunks = graph.open().feed("text", "hello world")["parts"]
    decoder = graph.open(decode=True)
    assert decoder.feed("parts", chunks[2]) == {}
    assert decoder.feed("parts", chunks[0]) == {}
    assert decoder.feed("parts", chunks[1]) == {"text": ["hello world"]}
    assert decoder.finish() == {}
    with pytest.raises(ValueError):
        decoder.feed("parts", chunks[0])
    with pytest.raises(ValueError):
        link_graph(
            specs.StreamGraphSpec((node("x", specs.BytesCodecSpec(), ("x",)),), ("x",))
        )


def test_reject_ring():
    reader = plan(
        specs.StreamPipelineSpec(
            buffer=specs.RingBufferSpec(max_records=1, overflow="reject")
        )
    ).reader()
    frame = reader.plan.encode(b"x")
    reader.feed(frame)
    with pytest.raises(BlockingIOError):
        reader.feed(frame)


def test_parquet():
    pa = pytest.importorskip("pyarrow")
    factory = link_container(specs.ParquetContainerSpec())
    table = pa.table({"value": [1, 2, 3]})
    enc = factory(True)
    enc.feed(table)
    dec = factory(False)
    dec.feed(enc.finish()[0])
    assert dec.finish()[0].equals(table)


@pytest.mark.parametrize("kind", ["vp8", "vp9", "h264"])
def test_video_packets(kind):
    av = pytest.importorskip("av")
    fmt = specs.VideoFormatSpec(64, 64)
    spec = getattr(specs, kind.capitalize() + "CodecSpec")(format=fmt)
    linked = link_stream_codec(spec)
    frame = av.VideoFrame(64, 64, "yuv420p")
    frame.pts = 0
    packets = Chain([linked.encoder]).run([frame], "finish")
    frames = Chain([linked.decoder]).run(packets, "finish")
    assert frames[0].width == 64
    if kind == "vp8":
        track = specs.MediaTrackSpec("cam", spec, fmt)
        factory = link_container(specs.WebMContainerSpec(tracks=(track,)))
        enc = factory(True)
        for packet in packets:
            enc.feed(packet)
        (data,) = enc.finish()
        assert data.startswith(bytes.fromhex("1a45dfa3"))
        dec = factory(False)
        dec.feed(data)
        assert Chain([linked.decoder]).run(dec.finish(), "finish")[0].height == 64


def test_opus():
    av = pytest.importorskip("av")
    linked = link_stream_codec(specs.OpusCodecSpec())
    frame = av.AudioFrame(format="s16", layout="stereo", samples=960)
    frame.sample_rate = 48000
    for plane in frame.planes:
        plane.update(bytes(plane.buffer_size))
    packets = Chain([linked.encoder]).run([frame], "finish")
    assert Chain([linked.decoder]).run(packets, "finish")[0].sample_rate == 48000


def test_two_track_graph_mux_demux():
    av = pytest.importorskip("av")
    video = specs.Vp8CodecSpec(format=specs.VideoFormatSpec(64, 64))
    audio = specs.OpusCodecSpec()
    tracks = tuple(
        specs.MediaTrackSpec(key, codec, codec.format)
        for key, codec in (("v", video), ("a", audio))
    )
    node = specs.StreamStageSpec
    graph = link_graph(
        specs.StreamGraphSpec(
            (
                node("v", video),
                node("a", audio),
                node("out", specs.WebMContainerSpec(tracks=tracks), ("v", "a")),
            ),
            ("out",),
        )
    )
    writer = graph.open()
    frame = av.VideoFrame(64, 64, "yuv420p")
    frame.pts = 0
    writer.feed("v", frame)
    samples = av.AudioFrame(format="s16", layout="stereo", samples=960)
    samples.sample_rate = 48000
    samples.pts = 0
    for plane in samples.planes:
        plane.update(bytes(plane.buffer_size))
    writer.feed("a", samples)
    (wire,) = writer.finish()["out"]
    reader = graph.open(decode=True)
    assert reader.feed("out", wire) == {}
    result = reader.finish()
    assert result["v"][0].width == 64
    assert result["a"][0].sample_rate == 48000


def test_stream_capabilities_and_split_utf8():
    from tigrbl_codecs import stream_capabilities

    assert stream_capabilities(specs.GzipCodecSpec()).supports_flush
    caps = stream_capabilities(specs.TextCodecSpec())
    assert caps.input_type == "text" and caps.incremental
    dec = link_stream_codec(specs.Base64CodecSpec()).decoder()
    assert dec.feed(b"Y") == ()
    assert dec.feed(b"Q==") == (b"a",)
    dec.feed(b"")
    with pytest.raises(ValueError):
        dec.feed(b"AAAA")


def test_oversized_gzip():
    import gzip

    decoder = link_stream_codec(specs.GzipCodecSpec(max_output_bytes=3)).decoder()
    with pytest.raises(ValueError):
        decoder.feed(gzip.compress(b"1234"))
    assert decoder.closed
