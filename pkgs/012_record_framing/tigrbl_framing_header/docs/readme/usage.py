from tigrbl_framing_header import HeaderFramingSpec, link


def total_size(header):
    return 1 + header[0]


writer = link(HeaderFramingSpec(1, total_size, 64)).new_framer()
assert writer.frame(b"\x02ok") == b"\x02ok"
