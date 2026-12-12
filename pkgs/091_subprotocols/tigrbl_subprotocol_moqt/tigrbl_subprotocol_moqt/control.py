"""Draft 23 sections 8.1 and 9.1. Bodies stay opaque until message validation."""

from tigrbl_ops_stream import StreamReader

SETUP = 0x2F00


def vi64(value: int) -> bytes:
    if not 0 <= value < 1 << 64:
        raise ValueError("vi64 out of range")
    for width in range(1, 9):
        if value < 1 << (width * 7):
            prefix = (1 << width) - 2
            return ((prefix << (width * 7)) | value).to_bytes(width, "big")
    return b"\xff" + value.to_bytes(8, "big")


def read_vi64(data, offset=0):
    if offset >= len(data):
        return None
    width = 9 - (data[offset] ^ 255).bit_length()
    end = offset + width
    if end > len(data):
        return None
    mask = (1 << (64 if width == 9 else width * 7)) - 1
    return int.from_bytes(data[offset:end], "big") & mask, end


def frame_control(kind, body, *, limit):
    if len(body) > limit:
        raise ValueError("control message too large")
    return vi64(kind) + vi64(len(body)) + body


class ControlReader:
    def __init__(self, *, limit):
        self.pending = bytearray()
        self.limit = limit
        self.started = False

    def feed(self, data, *, final=False):
        self.pending.extend(data)
        out = []
        cursor = 0
        while cursor < len(self.pending):
            parsed = read_vi64(self.pending, cursor)
            if parsed is None:
                break
            kind, offset = parsed
            parsed = read_vi64(self.pending, offset)
            if parsed is None:
                break
            length, start = parsed
            if length > self.limit:
                raise ValueError("control message too large")
            if (kind == SETUP) == self.started:
                raise ValueError("SETUP must appear once, first")
            if start + length > len(self.pending):
                break
            self.started = True
            cursor = start + length
            out.append((kind, bytes(self.pending[start:cursor])))
        del self.pending[:cursor]
        if final and self.pending:
            raise ValueError("truncated control message")
        return out

    def abort(self):
        self.pending.clear()


def control_stream(*, limit):
    """One managed reader per control stream, including terminal failure cleanup."""
    return StreamReader(ControlReader(limit=limit))
