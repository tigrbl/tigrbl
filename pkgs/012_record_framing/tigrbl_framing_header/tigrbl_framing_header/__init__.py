"""Fixed headers that describe the size of the entire application envelope."""

from collections.abc import Callable
from dataclasses import dataclass

from tigrbl_core._spec.framing import RecordFramingSpec
from tigrbl_framing_base import RecordFramingCapabilities, SizedFramer


@dataclass(frozen=True, slots=True)
class HeaderFramingSpec(RecordFramingSpec):
    header_size: int
    total_size: Callable[[bytes], int]
    max_record_bytes: int = 3 * 1024 * 1024

    def __post_init__(self):
        if not 0 < self.header_size <= self.max_record_bytes or not callable(
            self.total_size
        ):
            raise ValueError("invalid header framing")


class HeaderFramer(SizedFramer):
    spec_type = HeaderFramingSpec
    capabilities = RecordFramingCapabilities(
        "header", incremental=True, carrier_unit=False
    )

    @staticmethod
    def record_limit(spec, limit):
        if spec.header_size > limit:
            raise ValueError("header exceeds record limit")
        return limit

    def _prefix(self, data, pos):
        end = pos + self.spec.header_size
        if len(data) < end:
            return None
        size = self.spec.total_size(bytes(data[pos:end]))
        if type(size) is not int or size < self.spec.header_size:
            raise ValueError("invalid record length")
        return 0, size

    def frame(self, body):
        self._check(len(body))
        if self._prefix(body, 0) != (0, len(body)):
            raise ValueError("header length mismatch")
        return body


link = HeaderFramer.link
CAPABILITIES = HeaderFramer.capabilities
