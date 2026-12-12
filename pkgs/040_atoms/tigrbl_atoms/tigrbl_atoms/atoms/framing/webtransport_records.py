from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tigrbl_core._spec.framing import LengthPrefixedFramingSpec
from tigrbl_framing import Framer

DEFAULT_MAX_RECORD_BYTES = 3 * 1024 * 1024


def encode_jsonrpc_record(payload: Mapping[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    return Framer(LengthPrefixedFramingSpec()).frame(body)


def decode_jsonrpc_records(
    payload: bytes,
    *,
    max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES,
) -> tuple[list[dict[str, Any]], bytes]:
    records, remainder = _decode_bodies(payload, max_record_bytes)
    return [record for _, record in records], remainder


def _decode_bodies(payload: bytes, max_record_bytes: int):
    """Keep the original bytes alongside the validated envelope."""
    records = []
    decoder = Framer(
        LengthPrefixedFramingSpec(max_record_bytes=max_record_bytes), max_record_bytes
    )
    for body in decoder.feed(payload):
        value = json.loads(body.decode("utf-8"))
        if not isinstance(value, dict) or value.get("jsonrpc") != "2.0":
            raise ValueError("WebTransport control record must contain JSON-RPC 2.0")
        records.append((body, value))
    return records, decoder.remainder


@dataclass(slots=True)
class WebTransportRecordDecoder:
    max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES
    remainder: bytes = b""

    def feed(self, payload: bytes, *, final: bool = False) -> list[dict[str, Any]]:
        return [record for _, record in self.feed_bodies(payload, final=final)]

    def feed_bodies(
        self, payload: bytes, *, final: bool = False
    ) -> list[tuple[bytes, dict[str, Any]]]:
        records, self.remainder = _decode_bodies(
            self.remainder + bytes(payload), self.max_record_bytes
        )
        if final and self.remainder:
            self.remainder = b""
            raise ValueError("incomplete WebTransport control record")
        return records


__all__ = [
    "DEFAULT_MAX_RECORD_BYTES",
    "WebTransportRecordDecoder",
    "decode_jsonrpc_records",
    "encode_jsonrpc_record",
]
