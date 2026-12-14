"""Standalone whole message record framing."""

from tigrbl_core._spec.framing import WholeMessageFramingSpec
from tigrbl_framing_base import ByteFramer, RecordFramingCapabilities


class WholeMessageFramer(ByteFramer):
    spec_type = WholeMessageFramingSpec
    capabilities = RecordFramingCapabilities(
        "whole_message", incremental=False, carrier_unit=True, stateless_messages=True
    )

    def frame(self, body):
        self._check(len(body))
        return body

    def read_message(self, chunk):
        self._check(len(chunk))
        return bytes(chunk)

    def feed(self, chunk):
        return [self.read_message(chunk)]


link = WholeMessageFramer.link
CAPABILITIES = WholeMessageFramer.capabilities
