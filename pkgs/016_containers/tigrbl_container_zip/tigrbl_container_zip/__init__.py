"""Bounded zip provider."""

from io import BytesIO
from zipfile import ZIP_STORED, ZipFile

from tigrbl_container_base import ContainerCapabilities

KIND = "zip"
CAPABILITIES = ContainerCapabilities(KIND)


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


def link(spec):
    return lambda encode: ZipEntries(spec.max_bytes, encode)
