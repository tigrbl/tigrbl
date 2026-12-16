"""Session-local stream operations. Physical stream I/O belongs to the carrier."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from time import monotonic
from typing import Callable, Protocol

from tigrbl_core._spec import OpSpec


class Reader(Protocol):
    def feed(self, data: bytes, *, final: bool = False) -> list: ...


@dataclass
class StreamReader:
    """Retire a protocol-specific reader on FIN, cancellation or decoding failure."""

    reader: Reader
    closed: bool = field(default=False, init=False)

    def feed(self, data, *, final=False):
        if self.closed:
            raise ValueError("stream closed")
        try:
            records = self.reader.feed(data, final=final)
        except Exception:
            self.close()
            raise
        if final:
            self.close()
        return records

    def close(self):
        if not self.closed:
            self.closed = True
            abort = getattr(self.reader, "abort", None)
            if abort is not None:
                abort()


def _payload(value):
    if not isinstance(value, Mapping):
        raise TypeError("stream operations require mapping payloads")
    return value


def _identity(body):
    result = {}
    for key in ("session_id", "stream_id"):
        value = body.get(key)
        if value is not None:
            if type(value) not in (int, str) or value == "":
                raise ValueError(f"invalid {key}")
            result[key] = value
    return result


def _open_stream(payload, *, direction):
    """Build an open request. Allocation and confirmation belong to the binding."""
    body = _payload(payload)
    initiator = str(body.get("initiator", "client")).lower()
    if direction not in ("bidirectional", "unidirectional"):
        raise ValueError("invalid stream direction")
    if initiator not in ("client", "server"):
        raise ValueError("stream initiator must be 'client' or 'server'")
    result = dict(
        action="open_stream",
        direction=direction,
        initiator=initiator,
        **_identity(body),
    )
    for key in ("request_id", "role", "instance", "purpose", "inner_framing"):
        if body.get(key) is not None:
            result[key] = body[key]
    return result


async def open_bidi_stream(payload):
    return _open_stream(payload, direction="bidirectional")


async def open_unidi_stream(payload):
    return _open_stream(payload, direction="unidirectional")


def _termination(action, body):
    result = dict(action=action, **_identity(body))
    if body.get("code") is not None:
        result["code"] = int(body["code"])
    if body.get("reason") is not None:
        result["reason"] = str(body["reason"])
    return result


async def close_stream(payload):
    return _termination("close_stream", _payload(payload))


class StreamOperations:
    """One session's application operations. Run transitions on the owner loop."""

    def __init__(self, factories, *, clock: Callable[[], float] = monotonic):
        self.factories = factories
        self.clock = clock

    def create_stream(self, request_id, role, instance, *, initiator):
        return self.factories.reserve(
            request_id, role, instance, initiator=initiator, now=self.clock()
        )

    def accept_stream(self, request_id, stream_id):
        self.factories.attach(request_id, stream_id, now=self.clock())

    def reject_stream(self, request_id, *, code=None, reason=None):
        if request_id not in self.factories.pending:
            raise ValueError("unknown reservation")
        result = _termination("reject_stream", dict(code=code, reason=reason))
        self.factories.cancel(request_id)
        return dict(result, request_id=request_id)

    def cancel_stream(self, *, request_id=None, stream_id=None):
        if (request_id is None) == (stream_id is None):
            raise ValueError("specify exactly one request or stream")
        if request_id is not None:
            self.factories.cancel(request_id)
            return dict(action="cancel_stream", request_id=request_id)
        return self._end("cancel_stream", stream_id)

    def _end(self, action, stream_id, code=None, reason=None):
        result = _termination(
            action, dict(stream_id=stream_id, code=code, reason=reason)
        )
        self.factories.release(stream_id)
        return result

    def close_stream(self, stream_id, *, code=None, reason=None):
        return self._end("close_stream", stream_id, code, reason)

    def reset_stream(self, stream_id, *, code=None, reason=None):
        return self._end("reset_stream", stream_id, code, reason)

    def bind_stream(self, stream_id, resource):
        state = self.factories.states[stream_id]
        if resource is None or (
            state.resource is not None and state.resource != resource
        ):
            raise ValueError("invalid or conflicting stream resource")
        state.resource = resource
        return resource

    def pause_stream(self, stream_id):
        self.factories.states[stream_id].paused = True

    def resume_stream(self, stream_id):
        self.factories.states[stream_id].paused = False

    def grant_credit(self, stream_id, amount):
        """First grant enables outbound record counting for this stream."""
        if type(amount) is not int or amount <= 0:
            raise ValueError("credit must be a positive integer")
        state = self.factories.states[stream_id]
        state.credit = (state.credit or 0) + amount
        return state.credit

    def _direction(self, stream_id, *, sending):
        item, _ = self.factories.active[stream_id]
        state = self.factories.states[stream_id]
        factory = self.factories.plan.factories[item.role]
        if factory.stream.direction == "unidirectional":
            if sending != (factory.initiator == "server"):
                raise ValueError("stream direction unavailable")
        finished = state.send_finished if sending else state.receive_finished
        if finished:
            raise ValueError("stream direction finished")
        return state, factory

    def _finish(self, stream_id, *, sending):
        state, factory = self._direction(stream_id, sending=sending)
        if sending:
            state.send_finished = True
        else:
            state.receive_finished = True
            reader = self.factories.active[stream_id][1]
            (reader if state.pipeline else reader.framer).abort()
        if factory.stream.direction == "unidirectional" or (
            state.send_finished and state.receive_finished
        ):
            self.factories.release(stream_id)

    def flush_stream(self, stream_id):
        self._direction(stream_id, sending=True)
        return self.factories.drain(stream_id)

    def finish_stream(self, stream_id):
        self._direction(stream_id, sending=True)
        data = self.factories.drain(stream_id, final=True)
        self._finish(stream_id, sending=True)
        result = dict(action="finish_stream", stream_id=stream_id)
        if data:
            result["data"] = data
        return result

    def stop_sending(self, stream_id, *, code=None):
        result = _termination("stop_sending", dict(stream_id=stream_id, code=code))
        self._finish(stream_id, sending=False)
        return result

    def write_stream(self, stream_id, value):
        self._direction(stream_id, sending=True)
        return self.factories.encode(stream_id, value)

    def read_stream(self, stream_id, data, *, final=False):
        self._direction(stream_id, sending=False)
        records = self.factories.feed(stream_id, data, final=final)
        if final:
            self._finish(stream_id, sending=False)
        return records

    async def receive(self, stream_id, data, *, role, dispatch, final=False):
        if self.factories.active[stream_id][0].role != role:
            raise ValueError(f"expected {role} stream")
        try:
            return [
                await dispatch(record)
                for record in self.read_stream(stream_id, data, final=final)
            ]
        except Exception:
            self.factories.release(stream_id)
            raise


_OPEN = {fn.__name__: fn for fn in (open_bidi_stream, open_unidi_stream)}
_SESSION = {
    name: getattr(StreamOperations, name)
    for name in (
        "create_stream",
        "accept_stream",
        "reject_stream",
        "bind_stream",
        "close_stream",
        "reset_stream",
        "cancel_stream",
        "read_stream",
        "write_stream",
        "flush_stream",
        "finish_stream",
        "stop_sending",
        "pause_stream",
        "resume_stream",
        "grant_credit",
    )
}


def operation(name, *, hooks=()):
    """Build an internal declaration without capturing a session."""
    if name not in _OPEN and name not in _SESSION:
        raise KeyError(name)

    async def handle(ctx):
        payload = _payload(ctx["payload"])
        if name in _OPEN:
            return await _OPEN[name](payload)
        streams = StreamOperations(ctx["scope"]["state"]["tigrbl.factories"])
        return _SESSION[name](streams, **payload)

    return OpSpec(
        alias=name,
        target="custom",
        handler=handle,
        hooks=tuple(hooks),
        persist="skip",
        expose_routes=False,
        expose_rpc=False,
        expose_method=False,
    )
