from tigrbl_buffering import RingBuffer, BoundedFIFO
import pytest


def test_independent_offsets_overrun_and_recovery():
    now = 0
    ring = RingBuffer(2, 6, 10, clock=lambda: now)
    ring.append("header", size=1, initialization=True)
    slow, fast = ring.cursor(), ring.cursor()
    for i in range(5):
        ring.append(i, size=2, checkpoint=i == 3)
        assert ring.read(fast).value == i
    assert ring.read(slow).value == 3
    assert slow.discontinuity and slow.dropped == 3
    assert ring.read(ring.cursor(replay=True)).value == 3
    now = 11_000_000
    assert ring.read(slow) is None
    assert ring.bytes_used == 1
    ring.append(5, size=1)
    assert ring.read(slow) is None
    ring.append(6, size=1, checkpoint=True)
    assert ring.read(slow).value == 6
    assert ring.header.value == "header"


def test_fifo_backpressure():
    fifo = BoundedFIFO(2, 4)
    fifo.append(1, size=4)
    with pytest.raises(BlockingIOError):
        fifo.append(2, size=1)
    assert fifo.popleft() == 1
    fifo.append(2, size=1)
    assert fifo.popleft() == 2
