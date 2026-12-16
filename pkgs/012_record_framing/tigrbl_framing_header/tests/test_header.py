import pytest
from tigrbl_framing_header import HeaderFramingSpec, link


def test_header_retention_and_limits():
    plan = link(HeaderFramingSpec(1, lambda data: 1 + data[0], 4))
    reader = plan.new_framer()
    assert reader.feed(b"\x02a") == []
    assert reader.feed(b"b\x01x") == [b"\x02ab", b"\x01x"]
    assert reader.finish() == []
    assert reader.frame(b"\x01x") == b"\x01x"
    with pytest.raises(ValueError, match="mismatch"):
        reader.frame(b"\x02x")
    with pytest.raises(ValueError, match="maximum"):
        reader.feed(b"\x04")
    assert reader.remainder == b""
    reader.feed(b"\x02x")
    with pytest.raises(ValueError, match="incomplete"):
        reader.finish()
