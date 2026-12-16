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
