"""Per-session state for compiled stream factories. I/O stays with the carrier."""

from dataclasses import dataclass, field
from functools import partial
from typing import Any

from tigrbl_framing import RecordReader
from tigrbl_atoms.atoms import get

_READ, _WRITE, _FLUSH, _FINISH, _ABORT = (
    get("stream", key)[1] for key in ("read", "write", "flush", "finish", "abort")
)


@dataclass(frozen=True, slots=True)
class Reservation:
    role: str
    instance: str
    deadline: float


@dataclass(slots=True)
class StreamState:
    """Application flow state for one physical allocation, independent of QUIC."""

    resource: object | None = None
    paused: bool = False
    credit: int | None = None
    writer: Any = None
    pipeline: Any = None
    buffer: Any = None
    send_finished: bool = False
    receive_finished: bool = False


@dataclass(frozen=True, slots=True)
class StreamFactoryPlan:
    record: object
    pipeline: object = None

    def open(self):
        reader = (self.pipeline or self.record).reader()
        return StreamFactory(
            reader,
            StreamState(pipeline=self.pipeline, buffer=getattr(reader, "buffer", None)),
        )


@dataclass(slots=True)
class StreamFactory:
    reader: object
    state: StreamState


@dataclass(slots=True)
class StreamFactories:
    """Serialize transitions on the owner's event loop. Time is monotonic."""

    plan: Any
    pending: dict[str, Reservation] = field(default_factory=dict, init=False)
    active: dict[str | int, tuple[Reservation, RecordReader]] = field(
        default_factory=dict, init=False
    )
    states: dict[str | int, StreamState] = field(default_factory=dict, init=False)
    closed: bool = field(default=False, init=False)

    def reserve(self, request_id, role, instance, *, initiator, now):
        if self.closed:
            raise ValueError("session closed")
        factory = self.plan.factories[role]
        if initiator != factory.initiator:
            raise ValueError("wrong initiator")
        if request_id in self.pending:
            old = self.pending[request_id]
            if (old.role, old.instance) != (role, instance):
                raise ValueError("request conflict")
            return old
        owners = (*self.pending.values(), *(v[0] for v in self.active.values()))
        if any(r.role == role and r.instance == instance for r in owners):
            raise ValueError("duplicate instance")
        if sum(r.role == role for r in owners) >= factory.max_concurrent:
            raise ValueError("stream limit reached")
        item = Reservation(role, instance, now + factory.open_timeout_ms / 1000)
        self.pending[request_id] = item
        return item

    def cancel(self, request_id):
        self.pending.pop(request_id, None)

    def expire(self, now):
        expired = tuple(k for k, v in self.pending.items() if v.deadline <= now)
        for key in expired:
            self.cancel(key)
        return expired

    def attach(self, request_id, stream_id, *, now):
        """The caller closes late physical allocations if attachment fails."""
        item = self.pending.pop(request_id, None)
        if item is None or item.deadline <= now:
            raise ValueError("unknown or expired open")
        if stream_id in self.active:
            raise ValueError("duplicate physical stream")
        pipeline = getattr(self.plan, "pipelines", {}).get(item.role)
        allocation = StreamFactoryPlan(self.plan.records[item.role], pipeline).open()
        self.active[stream_id] = (item, allocation.reader)
        self.states[stream_id] = allocation.state

    def bind_encoder(self, stream_id):
        """Select the record plan once, but account for live credit on every write."""
        state = self.states[stream_id]
        plan = self.active[stream_id][1].plan

        if state.pipeline:
            return partial(self.encode, stream_id)
        return partial(self._encode, state, plan)

    def encode(self, stream_id, value):
        state = self.states[stream_id]
        try:
            return self._encode(state, self.active[stream_id][1].plan, value)
        except BlockingIOError:
            raise
        except Exception:
            if state.pipeline:
                self.release(stream_id)
            raise

    @staticmethod
    def _encode(state, plan, value):
        if state.paused or state.credit == 0:
            raise BlockingIOError("stream paused or out of credit")
        if state.send_finished:
            raise ValueError("stream send closed")
        if state.pipeline:
            if state.writer is None:
                state.writer = state.pipeline.writer()
            data = _WRITE(state.writer, {"values": (value,)})
        else:
            if state.writer is None:
                state.writer = plan.new_framer()
            data = state.writer.frame(plan.encode_body(value))
        if state.credit is not None:
            state.credit -= 1
        return data

    def drain(self, stream_id, *, final=False):
        state = self.states[stream_id]
        if not state.pipeline:
            return b""
        if state.send_finished:
            raise ValueError("stream send closed")
        if state.writer is None:
            state.writer = state.pipeline.writer()
        try:
            return (_FINISH if final else _FLUSH)(state.writer, {})
        except Exception:
            self.release(stream_id)
            raise

    def feed(self, stream_id, payload, *, final=False):
        _, reader = self.active[stream_id]
        try:
            return _READ(reader, {"data": payload, "final": final})
        except Exception:
            self.release(stream_id)
            raise

    def release(self, stream_id):
        state = self.states.pop(stream_id, None)
        if state and state.writer is not None:
            _ABORT(state.writer, {})
        item = self.active.pop(stream_id, None)
        if item:
            (item[1] if state and state.pipeline else item[1].framer).abort()

    def close(self):
        self.closed = True
        self.pending.clear()
        for stream_id in tuple(self.active):
            self.release(stream_id)
