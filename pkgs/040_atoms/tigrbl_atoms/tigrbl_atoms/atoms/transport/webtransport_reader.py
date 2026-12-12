from __future__ import annotations

import asyncio
import struct
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tigrbl_atoms.atoms.framing import WebTransportRecordDecoder
from tigrbl_atoms.atoms.transport.asgi_channel import STREAM_TERMINATION_EVENTS

MAX_EAGER_DRAIN_EVENTS = 16


class DecodedRecordEvent(dict):
    """Internal projection. ASGI event keys cannot supply trusted decoded data."""

    __slots__ = ("body", "envelope")

    def __init__(self, event, body, envelope):
        super().__init__(event)
        self.body = self["data"] = body
        self.envelope = envelope


@dataclass(slots=True)
class WebTransportReader:
    """Buffer a single carrier's fragmented, multiplexed input records."""

    pending: deque[dict[str, Any]] = field(default_factory=deque)
    control_decoders: dict[str, WebTransportRecordDecoder] = field(default_factory=dict)

    lane_defaults: dict[str, str] = field(default_factory=dict)
    partial: dict[str, bytearray] = field(default_factory=dict)
    buffered: int = 0
    closed_streams: set[str] = field(default_factory=set)

    async def terminate_stream(self, scope: dict[str, Any], stream_id: str) -> None:
        self.closed_streams.add(stream_id)
        self._discard_partial(stream_id)
        self.control_decoders.pop(stream_id, None)

    async def _read(
        self, receive: Callable[[], Awaitable[Mapping[str, Any]]]
    ) -> dict[str, Any]:
        while not self.pending:
            self.project_receive(await receive())
        return self.pending.popleft()

    async def _read_during_drain(
        self, receive: Callable[[], Awaitable[Mapping[str, Any]]]
    ) -> dict[str, Any] | None:
        if self.pending:
            return self.pending.popleft()
        reading = asyncio.create_task(self._read(receive))
        try:
            done, _ = await asyncio.wait((reading,), timeout=0.001)
            return reading.result() if done else None
        finally:
            if not reading.done():
                reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)

    async def receive_unit(
        self,
        receive: Callable[[], Awaitable[Mapping[str, Any]]],
        record: Callable[[Mapping[str, Any]], Awaitable[None]],
        *,
        eager_drain: bool,
    ) -> None:
        event = await self._read(receive)
        while (
            event.get("type") in STREAM_TERMINATION_EVENTS
            or event.get("type") == "webtransport.connect"
        ):
            await record(event)
            event = await self._read(receive)
        await record(event)
        if not eager_drain or event.get("jsonrpc_complete"):
            return
        for _ in range(MAX_EAGER_DRAIN_EVENTS):
            if event.get("type") == "webtransport.disconnect":
                break
            next_event = await self._read_during_drain(receive)
            if next_event is None:
                break
            event = next_event
            if (
                event.get("jsonrpc_complete")
                or event.get("type") in STREAM_TERMINATION_EVENTS
            ):
                self.pending.appendleft(event)
                break
            await record(event)

    def has_pending(self) -> bool:
        return bool(self.pending)

    def pop_pending(self) -> dict[str, Any]:
        return self.pending.popleft()

    def _discard_partial(self, stream_id: str) -> None:
        self.buffered -= len(self.partial.pop(stream_id, b""))

    def project_receive(self, message: Mapping[str, Any]) -> None:
        event = dict(message)
        event_type = event.get("type")
        stream_id = str(event.get("stream_id"))
        if event_type in STREAM_TERMINATION_EVENTS:
            if stream_id in self.closed_streams:
                return
            self.control_decoders.pop(stream_id, None)
            self._discard_partial(stream_id)
        elif (
            event_type == "webtransport.stream.receive"
            and stream_id in self.closed_streams
        ):
            return
        if event.get("framing") is None:
            if (
                event_type == "webtransport.datagram.receive"
                and "datagram" in self.lane_defaults
            ):
                event["framing"] = self.lane_defaults["datagram"]
            if event_type == "webtransport.stream.receive":
                lane = (
                    "bidi_stream"
                    if event.get("stream_direction", "bidi") == "bidi"
                    else "unidi_client_stream"
                )
                if lane in self.lane_defaults:
                    # A text/bytes binding without record delimiters ends at FIN.
                    raw = event.get("data", event.get("bytes", b""))
                    if self.buffered + len(raw) > 3 * 1024 * 1024:
                        self._discard_partial(stream_id)
                        raise ValueError("WebTransport session buffer limit exceeded")
                    if raw:
                        self.partial.setdefault(stream_id, bytearray()).extend(raw)
                        self.buffered += len(raw)
                    if event.get("more") is True:
                        return
                    event["data"] = bytes(self.partial.get(stream_id, b""))
                    self._discard_partial(stream_id)
                    event.pop("bytes", None)
                    event["framing"] = self.lane_defaults[lane]
        if (
            event_type != "webtransport.stream.receive"
            or str(event.get("stream_direction") or "bidi") != "bidi"
            or event.get("framing") not in {None, "jsonrpc"}
        ):
            self.pending.append(event)
            return
        data = event.get("data")
        if data is None:
            data = event.get("bytes")
        if not isinstance(data, (bytes, bytearray, memoryview)):
            self.pending.append(event)
            return
        raw = bytes(data)
        decoder = self.control_decoders.get(stream_id)
        if decoder is None and raw.lstrip().startswith((b"{", b"[")):
            # Compatibility for unframed peers while declared framed bindings
            # migrate. New peers must use uint32 big-endian record boundaries.
            self.pending.append(event)
            return
        if decoder is None and len(raw) >= 4:
            declared_size = struct.unpack_from("!I", raw, 0)[0]
            if declared_size > 3 * 1024 * 1024:
                self.pending.append(event)
                return
        if decoder is None:
            decoder = WebTransportRecordDecoder()
            self.control_decoders[stream_id] = decoder
        more = event.get("more")
        records = decoder.feed_bodies(raw, final=more is False)
        if more is False:
            self.control_decoders.pop(stream_id, None)
        for index, (body, record) in enumerate(records):
            projected = DecodedRecordEvent(event, body, record)
            projected.pop("bytes", None)
            projected["framing"] = "jsonrpc"
            projected["jsonrpc_complete"] = True
            projected["more"] = more is not False or index < len(records) - 1
            self.pending.append(projected)

    def close(self) -> None:
        self.partial.clear()
        self.buffered = 0
        self.pending.clear()
        self.control_decoders.clear()
        self.closed_streams.clear()


__all__ = ["WebTransportReader"]
