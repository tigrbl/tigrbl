# Stateful record streams

A stream factory may opt into a pipeline. Existing record-only bindings keep
their normal codecs and byte framing. Raw transfer ownership and invocation
routing cannot be combined with a pipeline on the same binding.

```python
from tigrbl import (
    BufferSpec, BytesCodecSpec, LengthPrefixedFramingSpec, ProtocolStreamSpec,
    RecordSpec, StreamFactorySpec, StreamPipelineSpec, TextCodecSpec,
    WebTransportBindingSpec,
)

record = RecordSpec(BytesCodecSpec(), LengthPrefixedFramingSpec())
role = ProtocolStreamSpec(
    "text", "bidirectional", record,
    pipeline=StreamPipelineSpec(
        codec=TextCodecSpec(),
        buffer=BufferSpec("fifo", max_records=32, max_bytes=65536),
    ),
)
binding = WebTransportBindingSpec(
    profile="bidi_stream", lifetime="stream",
    stream_factory=StreamFactorySpec(role, "client", "on_demand"),
)
```

The compiler links the byte record, codec and container factories once.
For each stream the kernel allocates a reader and lazily opens a writer.
On send the codec feeds the container, then the record writer frames each
output. Receive reverses that order. A step can return zero or more values.
A flush drains currently available output. FIN drains each step in order,
including all upstream trailers. A reset aborts state without producing bytes.
The ASGI adapter sends the trailer on the final event. Direct StreamOperations
callers must send any data returned by finish_stream before closing the lane.

Text decoding preserves partial characters. The optional tigrbl-codecs[zstd]
extra uses bounded, independently decodable Zstandard frames per full block
or flush. ZIP holds numbered entries until finish. The WebM provider accepts
pre-muxed parts. Select byte-compatible stages and a record limit large enough
for the largest emitted part, including container or compression overhead.

The receive FIFO drains in bounded batches even if several batches arrive
together. A receive ring retains encoded records. Stateful records require
an application-defined safe restart point. For fan-out, allocate one ring per
publication and a cursor per subscriber, as in Present2Many. The browser
owns capture, playback and codec selection. Tigrcorn transports bytes.

## Ordered transforms

Use `stages` when the legacy codec-then-container order is insufficient.
The kernel opens each stage separately and reverses the order for reading.
A TAR archive followed by gzip is a composition. Its archive entries remain
separate after decoding.

```python
from tigrbl_core._spec import BytesCodecSpec, LengthPrefixedFramingSpec, RecordSpec, tar_gzip
from tigrbl_framing import RecordPlan
from tigrbl_kernel.stream_pipeline import link_pipeline

record = RecordPlan.link(RecordSpec(BytesCodecSpec(), LengthPrefixedFramingSpec()))
plan = link_pipeline(record, tar_gzip())
wire = plan.writer().write([b"first", b"second"], "finish")
assert plan.reader().feed(wire, final=True) == [b"first", b"second"]
```

ZIP and TAR accept numbered entries and never extract paths. Parquet requires
the optional PyArrow backend. File containers collect output until finish.
Their byte budgets limit serialized data. Native decoders and decoded tables
can consume additional memory. Use an outer resource limit for untrusted files.

## Named streams

`tigrbl_kernel.stream_graph.link_graph` compiles a standalone StreamGraphSpec.
Each StreamStageSpec names its inputs. Feed an open graph by root name and
read the lists keyed by output name. Call finish to collect delayed output.
Use open(decode=True) for the reverse direction. Fan-out is forward only.
Mux inputs use the track IDs in the container declaration. A graph with two
tracks is exercised in the kernel's test_two_track_graph_mux_demux.

Install the media extras of tigrbl-codecs and tigrbl-containers for PyAV.
Video and audio providers consume PyAV frames and emit packets. For codecs
requiring initialization bytes, pass the encoder's extradata to the decoder
spec. Backend availability depends on the installed FFmpeg build. The PCM
provider accepts one tuple per sample frame. WAV takes interleaved signed
16-bit or 32-bit little-endian PCM. WebM without track declarations retains
the incremental relay path. With declarations it uses the file muxer.

## Application framing

The tigrbl-framing-media provider wraps a MediaFrame as TPM1. Pair it with
the byte codec and HeaderFramingSpec using MEDIA_HEADER.size and the
MediaFramingSpec.total_size callback. It preserves the track, sequence,
timestamp in microseconds, keyframe, initialization and discontinuity flags.
The browser still supplies the WebM bytes. No server-side transcoding or
RTP session is required. The optional fragment stage belongs to the named
graph and uses its own bounded reassembly protocol.
