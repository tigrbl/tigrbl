from tigrbl_buffering import BoundedFIFO

queue = BoundedFIFO(max_records=2, max_bytes=32)
queue.append(b"first", size=5)
queue.append(b"next", size=4)
assert queue.popleft() == b"first"
assert queue.bytes_used == 4
