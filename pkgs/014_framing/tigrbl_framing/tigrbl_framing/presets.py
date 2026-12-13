"""Reusable record declarations without provider or transport state."""

from tigrbl_core._spec.framing import DelimiterFramingSpec, RecordSpec
from tigrbl_core._spec.serialization import JsonCodecSpec


def ndjson_record(*, max_record_bytes=3 * 1024 * 1024):
    """Incremental newline-delimited JSON. The legacy batch adapter also accepts CRLF."""
    return RecordSpec(
        JsonCodecSpec(),
        record_framing=DelimiterFramingSpec(b"\n"),
        max_record_bytes=max_record_bytes,
    )
