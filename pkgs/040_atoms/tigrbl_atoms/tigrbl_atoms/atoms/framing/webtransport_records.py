from __future__ import annotations

import json
from functools import lru_cache
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from tigrbl_core._spec.framing import JsonRpcFramingSpec, LengthPrefixedFramingSpec
from tigrbl_framing import ByteFramer
from .records import RecordPlan

DEFAULT_MAX_RECORD_BYTES = 3 * 1024 * 1024


def _plan(limit):
    return RecordPlan.link(
        JsonRpcFramingSpec().record(
            LengthPrefixedFramingSpec(max_record_bytes=limit),
            max_record_bytes=limit,
            ensure_ascii=True,
        )
    )


def _control_plan(limit):
    if limit != DEFAULT_MAX_RECORD_BYTES:
        return _plan(limit)
    return _default_plan()


@lru_cache(maxsize=1)
def _default_plan():
    return _plan(DEFAULT_MAX_RECORD_BYTES)


def bind_jsonrpc_writer():
    plan = _default_plan()
    frame = plan.new_framer().frame
    encode = plan.codec.encode

    def write(payload):
        try:
            data = encode(payload)
        except TypeError:
            # Retain the legacy default=str conversion for non-JSON scalar values.
            data = json.dumps(
                payload, separators=(",", ":"), default=str, allow_nan=False
            ).encode("utf-8")
        return frame(data)

    return write


def encode_jsonrpc_record(payload: Mapping[str, Any]) -> bytes:
    return bind_jsonrpc_writer()(payload)


def decode_jsonrpc_records(
    payload: bytes,
    *,
    max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES,
) -> tuple[list[dict[str, Any]], bytes]:
    records, remainder = _decode_bodies(payload, max_record_bytes)
    return [record for _, record in records], remainder


def _decode_bodies(payload: bytes, max_record_bytes: int):
    """Keep the original bytes alongside the validated envelope."""
    decoder = _control_plan(max_record_bytes).new_framer()
    return _decode_records(decoder.feed(payload)), decoder.remainder


def _decode_records(bodies):
    records = []
    for body in bodies:
        value = _default_plan().codec.decode(body)
        if not isinstance(value, dict) or value.get("jsonrpc") != "2.0":
            raise ValueError("WebTransport control record must contain JSON-RPC 2.0")
        records.append((body, value))
    return records


@dataclass(slots=True)
class WebTransportRecordDecoder:
    max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES
    remainder: bytes = b""
    _reader: ByteFramer | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def feed(self, payload: bytes, *, final: bool = False) -> list[dict[str, Any]]:
        return [record for _, record in self.feed_bodies(payload, final=final)]

    def feed_bodies(
        self, payload: bytes, *, final: bool = False
    ) -> list[tuple[bytes, dict[str, Any]]]:
        if self._reader is None:
            self._reader = _control_plan(self.max_record_bytes).new_framer()
            if self.remainder:
                payload = self.remainder + bytes(payload)
        try:
            records = _decode_records(self._reader.feed(payload))
            self.remainder = self._reader.remainder
            if final and self.remainder:
                raise ValueError("incomplete WebTransport control record")
        except Exception:
            self._reader.abort()
            self._reader = None
            self.remainder = b""
            raise
        if final:
            self._reader = None
        return records


__all__ = [
    "DEFAULT_MAX_RECORD_BYTES",
    "WebTransportRecordDecoder",
    "decode_jsonrpc_records",
    "encode_jsonrpc_record",
]
