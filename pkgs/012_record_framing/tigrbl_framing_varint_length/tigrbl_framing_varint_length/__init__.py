"""Standalone varint length record framing."""

from tigrbl_core._spec.framing import VarintLengthFramingSpec
from tigrbl_framing_base import SizedFramer, RecordFramingCapabilities


def _varint(value, dialect):
    if dialect == "quic":
        for flag, width in enumerate((1, 2, 4, 8)):
            bits = 8 * width - 2
            if value < 1 << bits:
                return ((flag << bits) | value).to_bytes(width, "big")
        raise ValueError("QUIC length overflow")
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


class VarintLengthFramer(SizedFramer):
    spec_type = VarintLengthFramingSpec
    capabilities = RecordFramingCapabilities(
        "varint_length", incremental=True, carrier_unit=False
    )

    def frame(self, body):
        self._check(len(body))
        return _varint(len(body), self.spec.dialect) + body

    def _prefix(self, data, pos):
        s = self.spec
        if s.dialect == "quic":
            width = 1 << (data[pos] >> 6)
            if len(data) - pos < width:
                return None
            return width, int.from_bytes(data[pos : pos + width], "big") & (
                (1 << (8 * width - 2)) - 1
            )
        size = 0
        for index, byte in enumerate(data[pos : pos + 10]):
            size |= (byte & 127) << (7 * index)
            if byte < 128:
                if index and byte == 0 or size >= 1 << 64:
                    raise ValueError("invalid varint")
                return index + 1, size
        if len(data) - pos >= 10:
            raise ValueError("unterminated varint")
        return None


link = VarintLengthFramer.link
CAPABILITIES = VarintLengthFramer.capabilities
