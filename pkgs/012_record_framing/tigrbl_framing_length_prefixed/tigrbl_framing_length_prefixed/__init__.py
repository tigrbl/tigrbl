"""Standalone length prefixed record framing."""

from tigrbl_core._spec.framing import LengthPrefixedFramingSpec
from tigrbl_framing_base import SizedFramer, RecordFramingCapabilities


class LengthPrefixedFramer(SizedFramer):
    spec_type = LengthPrefixedFramingSpec
    capabilities = RecordFramingCapabilities(
        "length_prefixed", incremental=True, carrier_unit=False
    )

    @staticmethod
    def record_limit(spec, limit):
        return min(limit, (1 << (8 * spec.width)) - 1)

    def frame(self, body):
        self._check(len(body))
        return len(body).to_bytes(self.spec.width, self.spec.byte_order) + body

    def _prefix(self, data, pos):
        width = self.spec.width
        if len(data) - pos < width:
            return None
        return width, int.from_bytes(data[pos : pos + width], self.spec.byte_order)


link = LengthPrefixedFramer.link
CAPABILITIES = LengthPrefixedFramer.capabilities
