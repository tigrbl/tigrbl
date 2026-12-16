"""Bounded tar provider."""

from tigrbl_container_base import ContainerCapabilities, FileSession

KIND = "tar"
CAPABILITIES = ContainerCapabilities(KIND)


def link(spec):
    import tarfile
    from contextlib import ExitStack
    from io import BytesIO

    class TarSession(FileSession):
        count = 0

        def __init__(self, encode):
            super().__init__(spec, encode)
            with ExitStack() as stack:
                if encode:
                    self.archive = stack.enter_context(
                        tarfile.open(fileobj=self.data, mode="w")
                    )
                self.resources = stack.pop_all()

        def add(self, value):
            if self.count >= 4096:
                raise ValueError("too many entries")
            info = tarfile.TarInfo(str(self.count))
            info.size = len(value)
            self.archive.addfile(info, BytesIO(value))
            self.count += 1

        def seal(self):
            self.resources.close()

        def abort(self):
            try:
                self.resources.close()
            finally:
                super().abort()

        def read(self):
            with tarfile.open(fileobj=self.data, mode="r:") as archive:
                remaining = spec.max_bytes
                for i, item in enumerate(archive):
                    remaining -= item.size
                    if (
                        remaining < 0
                        or i >= 4096
                        or item.name != str(i)
                        or not item.isreg()
                        or item.sparse
                        or item.size < 0
                    ):
                        raise ValueError("invalid numbered tar entry")
                    yield archive.extractfile(item).read()

    return TarSession
