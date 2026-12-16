from tigrbl_buffer_fifo import BoundedFIFO

buffer = BoundedFIFO(2, 32)
buffer.append(b"ok", size=2)
assert buffer.bytes_used == 2
