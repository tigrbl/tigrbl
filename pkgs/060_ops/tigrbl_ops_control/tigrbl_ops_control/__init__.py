"""Application control messages. No network I/O or automatic delivery guarantees."""

from collections.abc import Mapping
from tigrbl_core._spec import DispatchSpec, OpSpec


def _identifier(value):
    if type(value) not in (str, int) or value == "":
        raise ValueError("expected nonempty string or integer identifier")
    return value


def _code(payload):
    value = payload["code"]
    if not isinstance(value, str) or not value:
        raise ValueError("expected a nonempty error code")
    return value


def ack(payload):
    """The caller supplies the actual outcome. Never infer delivery or durability."""
    status = payload["status"]
    if not isinstance(status, str) or not status:
        raise ValueError("missing acknowledgement status")
    return {
        "type": "ack",
        "correlation_id": _identifier(payload["correlation_id"]),
        "status": status,
    }


def nack(payload):
    result = {
        "type": "nack",
        "correlation_id": _identifier(payload["correlation_id"]),
        "code": _code(payload),
    }
    if "retryable" in payload:
        if not isinstance(payload["retryable"], bool):
            raise ValueError("retryable must be boolean")
        result["retryable"] = payload["retryable"]
    return result


def pong(payload):
    result = {"type": "pong"}
    if "correlation_id" in payload:
        result["correlation_id"] = _identifier(payload["correlation_id"])
    return result


def ping(payload):
    """Answer an application heartbeat. Some protocols have no heartbeat ID."""
    return pong({"correlation_id": payload["id"]} if "id" in payload else {})


def error(payload):
    result = {"type": "error", "code": _code(payload)}
    if "correlation_id" in payload:
        result["correlation_id"] = _identifier(payload["correlation_id"])
    return result


_HANDLERS = {fn.__name__: fn for fn in (ack, nack, ping, pong, error)}


def dispatch_spec(discriminator="type"):
    return DispatchSpec(discriminator, tuple((name, name) for name in _HANDLERS))


async def close_session(payload):
    """Build a trusted close intent. Never register it as a peer message."""
    if not isinstance(payload, Mapping):
        raise TypeError("session operations require mapping payloads")
    result = {"action": "close_session"}
    for key, convert in (("session_id", _identifier), ("code", int), ("reason", str)):
        if payload.get(key) is not None:
            result[key] = convert(payload[key])
    return result


def operation(name, *, hooks=()):
    """Return an internal declaration for assembly through the Tigrbl lifecycle."""
    fn = close_session if name == "close_session" else _HANDLERS[name]

    async def handle(ctx):
        if fn is close_session:
            return await fn(ctx["payload"])
        return fn(ctx["payload"])

    return OpSpec(
        alias=name,
        target="custom",
        handler=handle,
        hooks=tuple(hooks),
        persist="skip",
        expose_rpc=False,
        expose_routes=False,
        expose_method=False,
    )


def resolve(spec, message):
    """Only permit aliases declared by this protocol and provided by this package."""
    if not isinstance(message, Mapping):
        raise ValueError("expected an application control record")
    name = message.get(spec.discriminator)
    if isinstance(name, str):
        target = dict(spec.operations).get(name)
        if target in _HANDLERS:
            return target
    raise ValueError("unknown control message")


def dispatch(spec, message):
    """Normalize an admitted control record. Only a ping generates a reply."""
    target = resolve(spec, message)
    try:
        return _HANDLERS[target](message)
    except KeyError as exc:
        raise ValueError(f"missing control field {exc}") from exc
