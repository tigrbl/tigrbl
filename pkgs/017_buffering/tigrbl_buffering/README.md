# tigrbl-buffering

Use a ring for replay and a bounded FIFO for lossless delivery with backpressure.
Own each buffer on one event loop or serialize access externally.

```python
from tigrbl_buffering import RingBuffer

history = RingBuffer(max_records=128, max_bytes=4096, max_age_ms=4000)
history.append(b"init", size=4, initialization=True)
history.append(b"start", size=5, checkpoint=True)
reader = history.cursor(replay=True)
assert history.header.value == b"init"
assert history.read(reader).value == b"start"
```

An initialization replaces the previous generation and consumes part of the
byte budget. A replay cursor starts at the newest retained checkpoint. A reader
that falls behind eviction waits for another checkpoint. Inspect the cursor's
`discontinuity` after a read and its cumulative `dropped` count. Active readers
own offsets, so they cannot pin evicted entries. Use an accurate size for every
entry and treat retained values as immutable.
