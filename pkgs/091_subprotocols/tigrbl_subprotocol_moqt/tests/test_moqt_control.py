import pytest
from tigrbl_subprotocol_moqt.control import (
    SETUP,
    ControlReader,
    frame_control,
    read_vi64,
    vi64,
)


def test_wire_vectors_and_setup():
    for n in (0, 127, 128, 16383, 16384, 2**49, 2**56, 2**64 - 1):
        encoded = vi64(n)
        assert read_vi64(encoded) == (n, len(encoded))
    wire = frame_control(SETUP, b"", limit=128)
    assert wire == bytes.fromhex("af0000")
    for cut in range(len(wire) + 1):
        reader = ControlReader(limit=128)
        assert reader.feed(wire[:cut]) + reader.feed(wire[cut:], final=True) == [
            (SETUP, b"")
        ]
        with pytest.raises(ValueError):
            reader.feed(wire)
    with pytest.raises(ValueError):
        ControlReader(limit=32).feed(b"\x01\x00")
    with pytest.raises(ValueError):
        ControlReader(limit=32).feed(wire[:2] + b"\x21")


def test_managed_stream_aborts_truncated_record():
    from tigrbl_subprotocol_moqt.control import control_stream

    stream = control_stream(limit=128)
    with pytest.raises(ValueError, match="truncated"):
        stream.feed(vi64(SETUP), final=True)
    assert stream.closed and not stream.reader.pending
