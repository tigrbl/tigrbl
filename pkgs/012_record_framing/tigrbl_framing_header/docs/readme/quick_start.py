from tigrbl_framing_header import HeaderFramingSpec, link


def size(header):
    return 1 + header[0]


reader = link(HeaderFramingSpec(1, size, 64)).new_framer()
assert reader.feed(b"\x02a") == []
assert reader.feed(b"b\x01c") == [b"\x02ab", b"\x01c"]
assert reader.finish() == []
