"""Server-sent events response primitive."""

from __future__ import annotations

from collections.abc import AsyncIterable, Iterable
from typing import Any

from tigrbl_framing import encode_sse_event as _encode_sse_event
from ._streaming_response import StreamingResponse


class EventStreamResponse(StreamingResponse):
    def __init__(
        self,
        events: Iterable[Any] | AsyncIterable[Any],
        status_code: int = 200,
        headers: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> None:
        merged_headers = [
            ("content-type", "text/event-stream; charset=utf-8"),
            ("cache-control", "no-cache"),
        ]
        if headers:
            if hasattr(headers, "items"):
                merged_headers.extend((str(k).lower(), str(v)) for k, v in headers.items())
            else:
                merged_headers.extend((str(k).lower(), str(v)) for k, v in headers)
        if hasattr(events, "__aiter__"):

            async def _aiter():
                async for item in events:  # type: ignore[union-attr]
                    yield _encode_sse_event(item)

            content = _aiter()
        else:
            content = [_encode_sse_event(item) for item in events]
        super().__init__(
            content,
            status_code=status_code,
            media_type="text/event-stream",
            headers=merged_headers,
        )


__all__ = ["EventStreamResponse"]
