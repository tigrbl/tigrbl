# tigrbl-containers

Container transforms accept complete byte parts. Instantiate one per direction.

```python
from tigrbl_containers import ZipEntries

writer = ZipEntries(4096, encode=True)
writer.feed(b"one")
writer.feed(b"two")
archive, = writer.finish()
reader = ZipEntries(4096, encode=False)
reader.feed(archive)
assert reader.finish() == (b"one", b"two")
```

ZIP uses bounded, numbered, uncompressed entries and produces output at finish.
WebM relays publisher-delimited parts beginning with an EBML initialization.
The publisher identifies independently decodable blocks. The relay checks for
a cluster boundary before treating a marked part as a checkpoint. It does
not transcode, mux or parse arbitrary recorder fragments.
