"""Bounded record extraction for headers with an embedded payload length."""


class HeaderRecordReader:
    """Emit whole records including the header. Inspect the length before copying bodies."""

    def __init__(self, header_size, payload_length, limit):
        if header_size <= 0 or limit < 0:
            raise ValueError("invalid record header or limit")
        self.header_size = header_size
        self.payload_length = payload_length
        self.limit = limit
        self._pending = bytearray()
        self._end = None

    def feed(self, chunk):
        data = memoryview(chunk)
        pos = 0
        while pos < len(data):
            if self._end is None:
                width = min(self.header_size - len(self._pending), len(data) - pos)
                self._pending.extend(data[pos : pos + width])
                pos += width
                if len(self._pending) < self.header_size:
                    return
                try:
                    length = self.payload_length(bytes(self._pending))
                    if type(length) is not int or not 0 <= length <= self.limit:
                        raise ValueError(
                            "record exceeds configured limit before allocation"
                        )
                except Exception:
                    self.abort()
                    raise
                self._end = self.header_size + length
            width = min(self._end - len(self._pending), len(data) - pos)
            self._pending.extend(data[pos : pos + width])
            pos += width
            if len(self._pending) == self._end:
                record = bytes(self._pending)
                self.abort()
                yield record

    def abort(self):
        self._pending.clear()
        self._end = None

    def finish(self):
        if self._pending:
            self.abort()
            raise ValueError("incomplete record")
        return []
