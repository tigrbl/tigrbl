"""Incremental byte framing. Each decoder belongs to one stream direction."""

from tigrbl_core._spec.framing import (
    DatagramFramingSpec,
    DelimiterFramingSpec,
    FixedSizeFramingSpec,
    LengthPrefixedFramingSpec,
    StreamRecordFramingSpec,
    VarintLengthFramingSpec,
    WholeMessageFramingSpec,
)

from .multipart import _decode_multipart_form_data as decode_multipart
from .multipart import _encode_multipart_form_data as encode_multipart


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


class Framer:
    def __init__(self, spec, max_record_bytes=3 * 1024 * 1024):
        self.spec = spec
        self.limit = min(
            max_record_bytes, getattr(spec, "max_record_bytes", max_record_bytes)
        )
        self._pending = bytearray()
        if self.limit <= 0:
            raise ValueError("invalid record limit")
        if isinstance(spec, LengthPrefixedFramingSpec):
            self.limit = min(self.limit, (1 << (8 * spec.width)) - 1)
        elif isinstance(spec, FixedSizeFramingSpec):
            self._check(spec.size)
        elif not isinstance(
            spec,
            (
                DelimiterFramingSpec,
                VarintLengthFramingSpec,
                WholeMessageFramingSpec,
                StreamRecordFramingSpec,
                DatagramFramingSpec,
            ),
        ):
            raise ValueError(
                "unsupported byte framer, multipart requires the multipart adapter"
            )

    @property
    def remainder(self):
        return bytes(self._pending)

    def _check(self, n):
        if n > self.limit:
            raise ValueError("record exceeds maximum size")

    def frame(self, body: bytes) -> bytes:
        self._check(len(body))
        s = self.spec
        if isinstance(s, LengthPrefixedFramingSpec):
            return len(body).to_bytes(s.width, s.byte_order) + body
        if isinstance(s, VarintLengthFramingSpec):
            return _varint(len(body), s.dialect) + body
        if isinstance(s, DelimiterFramingSpec):
            if (body + s.delimiter).find(s.delimiter) != len(body):
                raise ValueError("unescaped delimiter in record")
            return body + s.delimiter
        if isinstance(s, FixedSizeFramingSpec) and len(body) != s.size:
            raise ValueError("wrong record width")
        return body

    def _prefix(self, data, pos):
        s = self.spec
        if isinstance(s, FixedSizeFramingSpec):
            return 0, s.size
        if isinstance(s, LengthPrefixedFramingSpec):
            if len(data) - pos < s.width:
                return None
            return s.width, int.from_bytes(data[pos : pos + s.width], s.byte_order)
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

    def feed(self, chunk: bytes) -> list[bytes]:
        """Whole messages and datagrams require exactly one carrier unit per call."""
        if isinstance(
            self.spec, (WholeMessageFramingSpec, DatagramFramingSpec, StreamRecordFramingSpec)
        ):
            self._check(len(chunk))
            return [bytes(chunk)]
        out = []
        data = self._pending
        data.extend(chunk)
        pos = 0
        try:
            while pos < len(data):
                if isinstance(self.spec, DelimiterFramingSpec):
                    sep = self.spec.delimiter
                    end = data.find(sep, pos)
                    if end < 0:
                        self._check(len(data) - pos - len(sep) + 1)
                        break
                    self._check(end - pos)
                    out.append(bytes(data[pos:end]))
                    pos = end + len(sep)
                else:
                    prefix = self._prefix(data, pos)
                    if prefix is None:
                        break
                    width, size = prefix
                    self._check(size)
                    end = pos + width + size
                    if end > len(data):
                        break
                    out.append(bytes(data[pos + width : end]))
                    pos = end
        except ValueError:
            self.abort()
            raise
        del data[:pos]
        return out

    def finish(self):
        if self._pending:
            self.abort()
            raise ValueError("incomplete record")
        return []

    def abort(self):
        self._pending.clear()


__all__ = ["Framer", "encode_multipart", "decode_multipart"]
