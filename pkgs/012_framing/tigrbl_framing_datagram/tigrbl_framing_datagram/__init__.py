"""Standalone datagram record framing."""

from tigrbl_core._spec.framing import DatagramFramingSpec
from tigrbl_framing_base import ByteFramer, FramingCapabilities


class DatagramFramer(ByteFramer):
    spec_type = DatagramFramingSpec
    capabilities = FramingCapabilities("datagram", incremental=False, carrier_unit=True)

    def frame(self, body):
        self._check(len(body))
        return body

    def feed(self, chunk):
        self._check(len(chunk))
        return [bytes(chunk)]


link = DatagramFramer.link
CAPABILITIES = DatagramFramer.capabilities
