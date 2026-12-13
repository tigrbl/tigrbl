"""UTC timestamps for operations with monotonic atom offsets."""

from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import perf_counter_ns

# Atom offsets and nested hook/engine timestamps must share one UTC origin.
trace_clock: ContextVar[tuple[datetime, int] | None] = ContextVar(
    "tigrbl_trace_clock", default=None
)


def trace_timestamp() -> str:
    clock = trace_clock.get()
    if clock is None:
        return datetime.now(timezone.utc).isoformat()
    anchor, start_ns = clock
    elapsed = timedelta(microseconds=(perf_counter_ns() - start_ns) / 1000)
    return (anchor + elapsed).isoformat()
