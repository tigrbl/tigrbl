"""Container transforms. A WebM input is one publisher-delimited part."""

from io import BytesIO
from zipfile import ZIP_STORED, ZipFile

WEBM_CLUSTER = bytes.fromhex("1f43b675")
WEBM_HEADER = bytes.fromhex("1a45dfa3")


def webm_checkpoint(payload: bytes, *, keyframe: bool) -> bool:
    """The producer identifies the first independently decodable block."""
    return keyframe and payload.startswith(WEBM_CLUSTER)


class WebMParts:
    """Relay pre-muxed WebM parts without transcoding or reassembling a file."""

    def __init__(self, limit):
        self.limit = limit
        self.started = False

    def feed(self, data):
        if not data or len(data) > self.limit:
            raise ValueError("invalid WebM part size")
        if not self.started and not data.startswith(WEBM_HEADER):
            raise ValueError("missing WebM initialization")
        self.started = True
        return (data,)

    def finish(self):
        return ()

    def flush(self):
        return ()

    def abort(self):
        self.started = False


class ZipEntries:
    """Bounded archive of numbered byte entries. Decode only on final input."""

    def __init__(self, limit, encode):
        self.limit = limit
        self.encode = encode
        self.data = BytesIO()
        self.count = 0
        self.archive = ZipFile(self.data, "w") if encode else None

    def feed(self, data):
        if self.data.tell() + len(data) > self.limit:
            raise ValueError("archive size limit exceeded")
        if self.encode:
            if (
                self.count >= 4096
                or self.data.tell() + len(data) + 40 + 60 * (self.count + 1) + 22
                > self.limit
            ):
                raise ValueError("archive budget exceeded")
            self.archive.writestr(str(self.count), data)
            self.count += 1
        else:
            self.data.write(data)
        return ()

    def finish(self):
        if self.encode:
            self.archive.close()
            return (self.data.getvalue(),)
        with ZipFile(self.data) as archive:
            entries = archive.infolist()
            if len(entries) > 4096 or sum(i.file_size for i in entries) > self.limit:
                raise ValueError("archive budget exceeded")
            if any(
                i.compress_type != ZIP_STORED or i.filename != str(n)
                for n, i in enumerate(entries)
            ):
                raise ValueError("expected numbered stored entries")
            return tuple(archive.read(i) for i in entries)

    def flush(self):
        return ()

    def abort(self):
        if self.archive:
            self.archive.close()
        self.data.close()


def link_container(spec):
    if spec.kind == "webm":
        return lambda encode: WebMParts(spec.max_bytes)
    if spec.kind == "zip":
        return lambda encode: ZipEntries(spec.max_bytes, encode)
    raise ValueError(f"unknown container {spec.kind}")
