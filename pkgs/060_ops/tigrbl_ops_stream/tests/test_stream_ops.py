import pytest
from tigrbl_ops_stream import StreamReader, operation


class Reader:
    def __init__(self):
        self.aborts = 0

    def feed(self, data, *, final):
        if data == b"bad":
            raise ValueError("invalid record")
        return [data]

    def abort(self):
        self.aborts += 1


@pytest.mark.parametrize("fail", [False, True])
def test_retire_reader(fail):
    reader = Reader()
    stream = StreamReader(reader)
    if fail:
        with pytest.raises(ValueError, match="invalid record"):
            stream.feed(b"bad")
    else:
        assert stream.feed(b"end", final=True) == [b"end"]
    stream.close()
    assert reader.aborts == 1
    with pytest.raises(ValueError, match="closed"):
        stream.feed(b"again")


def test_stream_operations_are_internal():
    for name in ("reserve", "attach", "release", "expire", "cancel", "feed"):
        op = operation(name)
        assert op.alias == "stream_" + name
        assert not (op.expose_routes or op.expose_rpc or op.expose_method)
    with pytest.raises(KeyError):
        operation("close_session")
