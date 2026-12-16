"""Bounded parquet provider."""

from tigrbl_container_base import ContainerCapabilities, FileSession

KIND = "parquet"
CAPABILITIES = ContainerCapabilities(KIND)


def link(spec):
    import pyarrow.parquet as pq

    class Tables(FileSession):
        writer = None

        def add(self, value):
            if value.nbytes > spec.max_bytes:
                raise ValueError("oversized table")
            if self.writer is None:
                self.writer = pq.ParquetWriter(self.data, value.schema)
            self.writer.write_table(value)

        def seal(self):
            if self.writer is None:
                raise ValueError("expected a table")
            self.writer.close()

        def read(self):
            reader = pq.ParquetFile(self.data)
            if (
                sum(
                    reader.metadata.row_group(i).total_byte_size
                    for i in range(reader.num_row_groups)
                )
                > spec.max_bytes
            ):
                raise ValueError("oversized table")
            yield reader.read()

    return lambda encode: Tables(spec, encode)
