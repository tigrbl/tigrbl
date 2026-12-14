from __future__ import annotations

import json
from functools import lru_cache
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from tigrbl_core._spec.framing import JsonRpcFramingSpec, LengthPrefixedFramingSpec
from tigrbl_framing import RecordPlan, RecordReader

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
    return default_control_plan()


@lru_cache(maxsize=1)
def default_control_plan():
    return _plan(DEFAULT_MAX_RECORD_BYTES)


def bind_jsonrpc_writer():
    plan = default_control_plan()
    send = plan.bind_writer()

    def write(payload):
        try:
            return send(payload)
        except TypeError:
            # Preserve legacy conversion of scalar values without skipping validation.
            return send(json.loads(json.dumps(payload, default=str, allow_nan=False)))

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
    reader = _control_plan(max_record_bytes).reader()
    return _control_records(reader, payload), reader.framer.remainder


def _control_records(reader, payload):
    records = reader.feed_bodies(payload)
    if any(not isinstance(value, dict) for _, value in records):
        raise ValueError("control record requires one JSON-RPC object")
    return records


@dataclass(slots=True)
class JsonRpcRecordDecoder:
    max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES
    remainder: bytes = b""
    _reader: RecordReader | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def feed(self, payload: bytes, *, final: bool = False) -> list[dict[str, Any]]:
        return [record for _, record in self.feed_bodies(payload, final=final)]

    def feed_bodies(
        self, payload: bytes, *, final: bool = False
    ) -> list[tuple[bytes, dict[str, Any]]]:
        if self._reader is None:
            self._reader = _control_plan(self.max_record_bytes).reader()
            if self.remainder:
                payload = self.remainder + bytes(payload)
        try:
            records = _control_records(self._reader, payload)
            self.remainder = self._reader.framer.remainder
            if final and self.remainder:
                raise ValueError("incomplete JSON-RPC control record")
        except Exception:
            self._reader.framer.abort()
            self._reader = None
            self.remainder = b""
            raise
        if final:
            self._reader = None
        return records


__all__ = [
    "DEFAULT_MAX_RECORD_BYTES",
    "JsonRpcRecordDecoder",
    "decode_jsonrpc_records",
    "encode_jsonrpc_record",
]
