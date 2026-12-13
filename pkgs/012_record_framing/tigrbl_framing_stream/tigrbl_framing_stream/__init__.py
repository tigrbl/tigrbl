"""Standalone stream record framing."""

from tigrbl_core._spec.framing import StreamRecordFramingSpec
from tigrbl_framing_base import ByteFramer, RecordFramingCapabilities


class StreamRecordFramer(ByteFramer):
    spec_type = StreamRecordFramingSpec
    capabilities = RecordFramingCapabilities("stream", incremental=False, carrier_unit=False)

    def frame(self, body):
        self._check(len(body))
        return body

    def feed(self, chunk):
        self._check(len(chunk))
        return [bytes(chunk)]


link = StreamRecordFramer.link
CAPABILITIES = StreamRecordFramer.capabilities
