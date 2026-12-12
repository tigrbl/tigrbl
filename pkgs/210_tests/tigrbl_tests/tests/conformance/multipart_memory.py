"""Standalone memory probe. Run in a fresh interpreter outside pytest coverage."""

import tracemalloc

from tigrbl_core._spec.framing import MultipartFramingSpec
from tigrbl_framing_multipart import link


def measure(count):
    plan = link(MultipartFramingSpec("outer"))
    part = (
        b'Content-Disposition: form-data; name="chunk"\r\n\r\n'
        + b"x" * 65536
        + b"\r\n--outer"
    )
    tracemalloc.start()
    try:
        decoder = plan.new_decoder()
        decoder.feed(b"--outer\r\n")
        for i in range(count):
            emitted = decoder.feed(part + (b"--\r\n" if i == count - 1 else b"\r\n"))
            assert len(emitted) == 1 and len(emitted[0]["content"]) == 65536
            del emitted
        assert decoder.finish() == []
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


if __name__ == "__main__":
    for count in (32, 768):
        print(f"{count * 65536} payload bytes, {measure(count)} peak traced bytes")
