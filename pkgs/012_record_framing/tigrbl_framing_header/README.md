# tigrbl-framing-header

Use a fixed header to determine the total length of a variable-size envelope.
The reader keeps the header in the resulting bytes. The application owns the
header fields, version checks and meaning of the payload.

```python
from tigrbl_framing_header import HeaderFramingSpec, link

def size(header):
    return 1 + header[0]

reader = link(HeaderFramingSpec(1, size, 64)).new_framer()
assert reader.feed(b"\x02a") == []
assert reader.feed(b"b\x01c") == [b"\x02ab", b"\x01c"]
assert reader.finish() == []
```

For record composition register the provider module with a local
`FramingRegistry.register_record_framing(HeaderFramingSpec, provider)`.
The callback must be trusted application code.
