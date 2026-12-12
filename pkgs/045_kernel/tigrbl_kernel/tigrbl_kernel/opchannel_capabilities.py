from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

CAPABILITY_BITS: dict[str, int] = {
    "accept": 1 << 0,
    "recv": 1 << 1,
    "send": 1 << 2,
    "close": 1 << 3,
    "events": 1 << 4,
    "chunks.send": 1 << 5,
    "datagrams.recv": 1 << 6,
    "datagrams.send": 1 << 7,
    "metrics": 1 << 8,
}

_REQUIREMENTS: dict[tuple[str, str], tuple[str, ...]] = {
    ("websocket", "message.received"): ("accept", "recv", "send", "close"),
    ("ws", "message.received"): ("accept", "recv", "send", "close"),
    ("sse", "message.emit"): ("send", "close"),
    ("http.sse", "message.emit"): ("send", "close"),
    ("stream", "chunk.emit"): ("chunks.send", "close"),
    ("http.stream", "chunk.emit"): ("chunks.send", "close"),
    ("webtransport", "datagram.received"): (
        "datagrams.recv",
        "datagrams.send",
        "close",
    ),
}


def capability_mask(capabilities: Iterable[str]) -> int:
    mask = 0
    for capability in capabilities:
        token = str(capability)
        bit = CAPABILITY_BITS.get(token)
        if bit is not None:
            mask |= bit
    return mask


def compile_capability_requirements(
    *, binding: str, subevent: str
) -> dict[str, object]:
    required = _REQUIREMENTS.get((str(binding), str(subevent)), ("send", "close"))
    return {
        "binding": binding,
        "subevent": subevent,
        "required": required,
        "required_mask": capability_mask(required),
    }


class OpChannelCapabilityError(ValueError):
    def __init__(self, message: str, *, metadata: dict[str, object]) -> None:
        super().__init__(message)
        self.metadata = metadata


def verify_opchannel_capabilities(
    *,
    required: tuple[str, ...],
    adapter: Mapping[str, Any],
    binding: str | None = None,
    subevent: str | None = None,
) -> dict[str, object]:
    adapter_caps = tuple(str(item) for item in adapter.get("capabilities", ()) or ())
    required_caps = tuple(str(item) for item in required)
    required_mask = capability_mask(required_caps)
    adapter_mask = capability_mask(adapter_caps)
    missing = tuple(cap for cap in required_caps if cap not in adapter_caps)

    if adapter.get("stale") or missing:
        metadata: dict[str, object] = {
            "binding": binding,
            "subevent": subevent,
            "required": required_caps,
            "adapter": adapter_caps,
            "missing": missing,
            "required_mask": required_mask,
            "adapter_mask": adapter_mask,
        }
        reason = (
            "stale adapter" if adapter.get("stale") else f"missing {', '.join(missing)}"
        )
        raise OpChannelCapabilityError(
            f"adapter capability handshake failed before execution: {reason}",
            metadata=metadata,
        )

    return {
        "passed": True,
        "required": required_caps,
        "adapter": adapter_caps,
        "missing": (),
        "required_mask": required_mask,
        "adapter_mask": adapter_mask,
        "capability_mask": adapter_mask,
    }


__all__ = [
    "CAPABILITY_BITS",
    "capability_mask",
    "compile_capability_requirements",
    "OpChannelCapabilityError",
    "verify_opchannel_capabilities",
]
