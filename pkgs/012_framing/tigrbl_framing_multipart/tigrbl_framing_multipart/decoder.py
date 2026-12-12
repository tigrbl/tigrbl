"""Incremental MIME parsing with independent state for each container."""

from __future__ import annotations

from email import policy
from email.errors import MultipartInvariantViolationDefect
from email.parser import BytesHeaderParser
from email.message import Message

from tigrbl_codec_bytes import _as_bytes
from tigrbl_core._spec.framing import MultipartFramingSpec

from .layout import Budget, MultipartLimitError, Layout, media


class MultipartDecoder:
    """Return completed top-level parts, retaining only unfinished work."""

    def __init__(self, layout, boundary, parent=None):
        self.layout = layout
        self.budget = Budget(layout, boundary, parent)
        self.marker = b"\r\n--" + boundary.encode("ascii")
        self.pending = bytearray(b"\r\n")
        self.total = 0
        self.header_search = 0
        self.state = "preamble"
        self._reset_part()

    def _reset_part(self):
        self.part = None
        self.rule = None
        self.child = None
        self.raw = bytearray()
        self.size = 0

    def _headers(self, block):
        message = BytesHeaderParser(policy=policy.default).parsebytes(
            block + b"\r\n\r\n"
        )
        # Python 3.10 checks for a multipart body even in headers-only mode.
        # The incremental decoder validates the nested body separately.
        defects = [
            defect for defect in message.defects
            if not (isinstance(defect, MultipartInvariantViolationDefect)
                    and message.get_content_maintype() == "multipart")
        ]
        if defects or any(
            len(message.get_all(k, [])) > 1
            for k in (
                "content-type",
                "content-disposition",
                "content-transfer-encoding",
            )
        ):
            raise ValueError("invalid multipart/form-data framing headers")
        headers = {k.lower(): str(v) for k, v in message.items()}
        name = message.get_param("name", header="content-disposition")
        self.rule = self.layout.rules.get(name)
        self.limit = self.budget.begin_part(self.rule)
        self.part = {
            "headers": headers,
            "name": name,
            "filename": message.get_param("filename", header="content-disposition"),
        }
        content_type = headers.get("content-type")
        kind = media(content_type)[0] if content_type else None
        nested = self.rule.nested if self.rule else None
        if (
            self.rule
            and self.rule.spec.content_type
            and kind != self.rule.spec.content_type.lower()
        ):
            raise ValueError("multipart part media type mismatch")
        if nested or (kind and kind.startswith("multipart/")):
            if (
                not kind
                or not kind.startswith("multipart/")
                or (self.rule and not nested)
            ):
                raise ValueError("multipart part shape mismatch")
            if headers.get("content-transfer-encoding", "binary").lower() not in (
                "binary",
                "7bit",
                "8bit",
            ):
                raise ValueError("unsupported nested multipart transfer encoding")
            nested = nested or Layout.compile(MultipartFramingSpec(media_type=kind))
            token = nested.boundary(content_type=content_type)
            self.part["parts"] = []
            self.child = MultipartDecoder(nested, token, self.budget)

    def _write(self, data):
        if not data or self.state == "preamble":
            return
        self.size += len(data)
        if self.size > self.limit:
            raise MultipartLimitError("multipart part byte limit exceeded")
        if self.child:
            self.part["parts"].extend(self.child.feed(data))
        else:
            self.raw.extend(data)

    def _complete(self):
        result = self.part
        if self.child:
            result["parts"].extend(self.child.finish())
        else:
            body = bytes(self.raw)
            transfer = result["headers"].get("content-transfer-encoding", "").lower()
            if transfer in ("base64", "quoted-printable"):
                msg = Message()
                msg["Content-Transfer-Encoding"] = transfer
                msg.set_payload(body)
                body = msg.get_payload(decode=True)
            result["content"] = (
                self.rule.codec.decode(body) if self.rule and self.rule.codec else body
            )
        self._reset_part()
        return result

    def _drain(self, final=False):
        # A marker can span two reads. Retain the possible prefix and validate
        # the line ending before interpreting boundary-like bytes in a file.
        buf = self.pending
        out = []
        pos = 0
        while pos < len(buf):
            if self.state == "epilogue":
                pos = len(buf)
                break
            if self.state == "headers":
                empty = buf.startswith(b"\r\n", pos)
                end = pos if empty else buf.find(b"\r\n\r\n", pos + self.header_search)
                if (
                    end - pos if end >= 0 else len(buf) - pos - 3
                ) > self.budget.header_limit:
                    raise MultipartLimitError("multipart header byte limit exceeded")
                if end < 0:
                    self.header_search = max(0, len(buf) - pos - 3)
                    break
                self.header_search = 0
                self._headers(bytes(buf[pos:end]))
                pos = end + (2 if empty else 4)
                self.state = "body"
                continue
            index = buf.find(self.marker, pos)
            if index < 0:
                end = max(pos, len(buf) - len(self.marker) + 1)
                self._write(buf[pos:end])
                pos = end
                break
            self._write(buf[pos:index])
            pos = index
            start = index + len(self.marker)
            if len(buf) - start < 2:
                break
            closing = buf.startswith(b"--", start)
            suffix = start + (2 if closing else 0)
            while suffix < len(buf) and buf[suffix] in (9, 32):
                suffix += 1
                if suffix - start > self.budget.header_limit + 2:
                    raise MultipartLimitError("multipart boundary padding exceeded")
            if closing and suffix == len(buf) and final:
                pos = suffix
            elif buf.startswith(b"\r\n", suffix):
                pos = suffix + 2
            elif suffix + 2 > len(buf) and not final:
                break
            else:
                self._write(buf[pos : pos + 1])
                pos += 1
                continue
            if self.state == "body":
                out.append(self._complete())
            elif closing:
                raise ValueError("invalid multipart/form-data framing parts")
            self.state = "epilogue" if closing else "headers"
        del buf[:pos]
        return out

    def feed(self, chunk, *, final=False):
        if self.state == "closed":
            raise ValueError("multipart decoder closed")
        try:
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise ValueError("invalid multipart/form-data framing payload")
            self.total += chunk.nbytes if isinstance(chunk, memoryview) else len(chunk)
            self.budget.check_total(self.total)
            data = _as_bytes(chunk, "multipart/form-data")
            result = []
            for pos in range(0, len(data), 65536):
                self.pending.extend(data[pos : pos + 65536])
                result.extend(self._drain())
            if final:
                result.extend(self._drain(final=True))
                if self.state != "epilogue":
                    raise ValueError("incomplete multipart/form-data framing payload")
                self.abort()
            return result
        except Exception:
            self.abort()
            raise

    async def iter_parts(self, chunks):
        """Consume an async byte source and discard partial state on cancellation."""
        try:
            async for chunk in chunks:
                for part in self.feed(chunk):
                    yield part
            for part in self.finish():
                yield part
        finally:
            self.abort()

    def finish(self):
        return self.feed(b"", final=True)

    def abort(self):
        self.state = "closed"
        self.pending.clear()
        if self.child:
            self.child.abort()
        self._reset_part()
