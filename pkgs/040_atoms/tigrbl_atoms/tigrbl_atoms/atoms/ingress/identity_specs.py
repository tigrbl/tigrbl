"""Identity dependencies for built-in ASGI ingress and invocation steps."""

from tigrbl_core._spec import AtomCompilationSpec, AtomLifetime, AtomSpec


def _identity(name, lifetime, *requires):
    return AtomSpec(
        name="identity." + name,
        anchor="INGRESS_BEGIN"
        if lifetime != AtomLifetime.INVOCATION
        else "INGRESS_DISPATCH",
        lifetime=lifetime,
        requires=requires,
        provides=(name,),
        compilation=AtomCompilationSpec(bindable=True),
    )


CONNECTION = _identity("connection", AtomLifetime.CONNECTION)
REQUEST = _identity("request", AtomLifetime.REQUEST, "connection")
SESSION = _identity("session", AtomLifetime.SESSION, "connection")
STREAM = _identity("stream", AtomLifetime.STREAM, "session")
RECORD = _identity("record", AtomLifetime.RECORD, "session")


def invocation(source):
    return _identity("invocation", AtomLifetime.INVOCATION, *source.provides)


HTTP = (CONNECTION, REQUEST, invocation(REQUEST))
WEBSOCKET = (CONNECTION, SESSION, RECORD, invocation(RECORD))
# Datagram events use the session. Stream projection runs only for stream events.
WEBTRANSPORT = (CONNECTION, SESSION, STREAM, RECORD, invocation(RECORD))
