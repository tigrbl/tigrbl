from tigrbl_buffer_ring import RingBuffer

buffer = RingBuffer(2, 32)
buffer.append(b"ok", size=2)
assert buffer.bytes_used == 2
