"""Standalone delimiter record framing."""

from tigrbl_core._spec.framing import DelimiterFramingSpec
from tigrbl_framing_base import ByteFramer, RecordFramingCapabilities


class DelimiterFramer(ByteFramer):
    spec_type = DelimiterFramingSpec
    capabilities = RecordFramingCapabilities(
        "delimiter", incremental=True, carrier_unit=False
    )

    def frame(self, body):
        self._check(len(body))
        sep = self.spec.delimiter
        if (body + sep).find(sep) != len(body):
            raise ValueError("unescaped delimiter in record")
        return body + sep

    def feed(self, chunk):
        data = self._pending
        data.extend(chunk)
        sep = self.spec.delimiter
        out = []
        pos = 0
        try:
            while pos < len(data):
                end = data.find(sep, pos)
                if end < 0:
                    self._check(len(data) - pos - len(sep) + 1)
                    break
                self._check(end - pos)
                out.append(bytes(data[pos:end]))
                pos = end + len(sep)
        except ValueError:
            self.abort()
            raise
        del data[:pos]
        return out


link = DelimiterFramer.link
CAPABILITIES = DelimiterFramer.capabilities
