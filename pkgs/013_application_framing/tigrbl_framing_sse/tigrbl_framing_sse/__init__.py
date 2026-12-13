"""Server-sent event wire formatting."""

from typing import Any
import json
from tigrbl_core._spec.framing import SseFramingSpec
from tigrbl_core._spec.framing import ApplicationFrameCapabilities, StructuredFraming


def encode_sse(payload: Any) -> bytes:
    lines: list[str] = []
    for key in ("event", "id", "retry", "data"):
        if key in payload:
            lines.append(f"{key}: {payload[key]}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


CAPABILITIES = ApplicationFrameCapabilities("sse", representation="sequence", supports_decode=False)


def link(spec):
    if not isinstance(spec, SseFramingSpec):
        raise TypeError("expected SseFramingSpec")
    return StructuredFraming(CAPABILITIES, encode_sse, None)


def encode_sse_event(event: Any) -> bytes:
    if isinstance(event, (bytes, bytearray, memoryview)):
        payload = bytes(event)
        return payload if payload.endswith(b"\n\n") else payload + b"\n\n"
    if isinstance(event, str):
        return f"data: {event}\n\n".encode("utf-8")
    if isinstance(event, dict):
        lines: list[str] = []
        event_name = event.get("event")
        if event_name is not None:
            lines.append(f"event: {event_name}")
        event_id = event.get("id")
        if event_id is not None:
            lines.append(f"id: {event_id}")
        retry = event.get("retry")
        if retry is not None:
            lines.append(f"retry: {retry}")
        data = event.get("data")
        if data is None:
            lines.append("data:")
        elif isinstance(data, str):
            for part in data.splitlines() or [data]:
                lines.append(f"data: {part}")
        else:
            dumped = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            lines.append(f"data: {dumped}")
        return ("\n".join(lines) + "\n\n").encode("utf-8")
    dumped = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
    return f"data: {dumped}\n\n".encode("utf-8")
