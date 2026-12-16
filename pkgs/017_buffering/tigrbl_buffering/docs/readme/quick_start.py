from tigrbl_buffering import RingBuffer

history = RingBuffer(max_records=128, max_bytes=4096, max_age_ms=4000)
history.append(b"init", size=4, initialization=True)
history.append(b"start", size=5, checkpoint=True)
reader = history.cursor(replay=True)
assert history.header.value == b"init"
assert history.read(reader).value == b"start"
