"""Standalone fixed size record framing."""

from tigrbl_core._spec.framing import FixedSizeFramingSpec
from tigrbl_framing_base import SizedFramer, RecordFramingCapabilities


class FixedSizeFramer(SizedFramer):
    spec_type = FixedSizeFramingSpec
    capabilities = RecordFramingCapabilities(
        "fixed_size", incremental=True, carrier_unit=False
    )

    @staticmethod
    def record_limit(spec, limit):
        if spec.size > limit:
            raise ValueError("record exceeds maximum size")
        return limit

    def frame(self, body):
        self._check(len(body))
        if len(body) != self.spec.size:
            raise ValueError("wrong record width")
        return body

    def _prefix(self, data, pos):
        return 0, self.spec.size


link = FixedSizeFramer.link
CAPABILITIES = FixedSizeFramer.capabilities
