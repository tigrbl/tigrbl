"""Request, transport, stream, and invocation identity at ingress."""

from collections.abc import Mapping
import re
from os import urandom

from tigrbl_atoms.protocol_scope import scope_type as projected_scope_type


def _has_traceparent(headers):
    for key, _ in headers:
        if key.lower() == b"traceparent":
            return True
    return False


def _bound_request(scope, state, metadata):
    """Read reusable facts only when the live v1 mapping still agrees."""
    connection = getattr(metadata, "connection", None)
    connection_id = getattr(connection, "connection_id", None)
    request = metadata.get("request_id")
    if (type(connection_id) is not str or not connection_id.strip() or type(metadata.get("version")) is not int
            or metadata["version"] != 1 or connection_id != metadata.get("connection_id")
            or type(request) is not str or not request.strip() or "transport_session_id" in metadata):
        return None
    result = {"connection_id": connection_id, "request_id": request}
    stream = metadata.get("http_stream_id")
    if stream is not None:
        if not isinstance(stream, str) or not re.fullmatch(r"0|[1-9][0-9]*", stream):
            return None
        result["http_stream_id"] = stream
    if state.get("tigrbl_trusted_correlation") is True or _has_traceparent(scope.get("headers", ())):
        result["correlation_id"] = _trusted_correlation(scope) or _uuid_hex()
        result.update(_trace_identity(scope))
    else:
        raw = bytearray(urandom(40))
        for offset in (0, 16):
            raw[offset + 6] = (raw[offset + 6] & 15) | 64
            raw[offset + 8] = (raw[offset + 8] & 63) | 128
        text = raw.hex()
        result["correlation_id"] = text[:32]
        result["trace_id"] = text[32:64]
        result["span_id"] = text[64:]
    return result


def _uuid_hex():
    """Build UUIDv4 hex directly without allocating an intermediate UUID."""
    data = bytearray(urandom(16))
    data[6] = (data[6] & 0x0F) | 0x40
    data[8] = (data[8] & 0x3F) | 0x80
    return data.hex()


_UUID_OFFSETS = {
    2: (0, 16),
    3: (0, 16, 32),
    4: (0, 16, 32, 48),
    5: (0, 16, 32, 48, 64),
}


def _uuid_fields_and_span(count):
    """One entropy request for independent UUIDv4 fields and a final span."""
    raw = bytearray(urandom(16 * count + 8))
    for offset in _UUID_OFFSETS[count]:
        raw[offset + 6] = (raw[offset + 6] & 15) | 64
        raw[offset + 8] = (raw[offset + 8] & 63) | 128
    return raw.hex()


def _fresh_http_identity():
    text = _uuid_fields_and_span(3)
    return {"request_id": text[:32], "correlation_id": text[32:64],
            "trace_id": text[64:96], "span_id": text[96:]}


def _opaque(value):
    return value if isinstance(value, str) and value.strip() else None


def _legacy_transport_session(scope, extensions, scope_type):
    if scope_type == "http":
        return None
    unit = extensions.get("tigrcorn.unit")
    unit = unit if isinstance(unit, Mapping) else {}
    state = scope.get("ext")
    state = state if isinstance(state, Mapping) else {}
    lane = state.get("webtransport")
    lane = lane if isinstance(lane, Mapping) else {}
    if scope_type not in {"websocket", "webtransport"}:
        return None
    candidates = {
        str(value) for value in (scope.get("session_id"), lane.get("session_id"), unit.get("session_id"))
        if value is not None
    }
    if len(candidates) > 1 and "tigr.transport_identity" in extensions:
        raise ValueError("conflicting ASGI transport session identities")
    return next(
        (str(value) for value in (scope.get("session_id"), lane.get("session_id"), unit.get("session_id"))
         if value is not None),
        None,
    )


def _trusted_correlation(scope):
    state = scope.get("state")
    if not isinstance(state, Mapping) or state.get("tigrbl_trusted_correlation") is not True:
        return None
    values = [value for key, value in scope.get("headers", ()) if key.lower() == b"x-correlation-id"]
    if len(values) == 1 and re.fullmatch(rb"[A-Za-z0-9_.:-]{1,128}", values[0]):
        return values[0].decode("ascii")
    return None


def _trace_identity(scope):
    values = [value for key, value in scope.get("headers", ()) if key.lower() == b"traceparent"]
    if len(values) == 1 and re.fullmatch(rb"00-[a-f0-9]{32}-[a-f0-9]{16}-[a-f0-9]{2}", values[0]):
        _, trace_id, parent_id, flags = values[0].decode("ascii").split("-")
        if int(trace_id, 16) and int(parent_id, 16):
            return {
                "trace_id": trace_id, "parent_span_id": parent_id,
                "span_id": urandom(8).hex(), "trace_flags": flags,
            }
    return {"trace_id": _uuid_hex(), "span_id": urandom(8).hex()}


def prepare_transport_identity(scope, *, borrow=False, scope_type=None):
    """Resolve carrier metadata once, retaining WT identity across dispatches."""
    if scope_type is None:
        scope_type = projected_scope_type(scope)
    if scope_type not in {"http", "websocket", "webtransport"}:
        return {}
    state = scope.setdefault("state", {})
    if type(state) is not dict and not isinstance(state, dict):
        state = {}
        scope["state"] = state
    if type(state) is not dict or state:
        existing = state.get("_tigrbl_transport_identity")
        if isinstance(existing, dict):
            return existing.copy()

    extensions = scope.get("extensions")
    if extensions is None or (
        type(extensions) is not dict and not isinstance(extensions, Mapping)
    ):
        extensions = {}
    if "tigr.transport_identity" in extensions:
        metadata = extensions["tigr.transport_identity"]
    else:
        normalized = scope.get("ext")
        metadata = normalized.get("transport_identity") if normalized is not None and isinstance(normalized, Mapping) else None
    if scope_type == "http" and metadata is not None and type(metadata) is not dict and isinstance(metadata, dict):
        identity = _bound_request(scope, state, metadata)
        if identity is not None:
            state["_tigrbl_transport_identity"] = identity if borrow else identity.copy()
            return identity
    if (scope_type == "http" and metadata is None
            and ((type(state) is dict and not state) or state.get("tigrbl_trusted_correlation") is not True)
            and type(headers := scope.get("headers", ())) in (list, tuple)
            and not _has_traceparent(headers)):
        identity = _fresh_http_identity()
        state["_tigrbl_transport_identity"] = identity if borrow else identity.copy()
        return identity
    legacy_session = _legacy_transport_session(scope, extensions, scope_type)
    identity = {}
    if metadata is not None:
        if not isinstance(metadata, Mapping) or type(metadata.get("version")) not in {int, float} or metadata["version"] != 1:
            identity["identity_diagnostic"] = "unsupported_transport_identity"
        else:
            connection = _opaque(metadata.get("connection_id"))
            request = _opaque(metadata.get("request_id"))
            session = _opaque(metadata.get("transport_session_id"))
            if not connection or (scope_type == "http" and (not request or session)) or (
                scope_type != "http" and not session
            ):
                identity["identity_diagnostic"] = "invalid_transport_identity"
            elif legacy_session and session != legacy_session:
                raise ValueError("conflicting ASGI transport session identities")
            else:
                identity["connection_id"] = connection
                if request:
                    identity["request_id" if scope_type == "http" else "opening_request_id"] = request
                if session:
                    identity["transport_session_id"] = session
                carrier_stream = metadata.get("http_stream_id")
                if isinstance(carrier_stream, str) and re.fullmatch(r"0|[1-9][0-9]*", carrier_stream):
                    identity["http_stream_id"] = carrier_stream

    if scope_type == "http":
        if "request_id" not in identity:
            identity["request_id"] = _uuid_hex()
        identity["correlation_id"] = _trusted_correlation(scope) or _uuid_hex()
        identity.update(_trace_identity(scope))
    else:
        if "transport_session_id" not in identity:
            identity["transport_session_id"] = legacy_session or _uuid_hex()
        if scope_type == "webtransport":
            identity["correlation_id"] = _uuid_hex()
    state["_tigrbl_transport_identity"] = identity if borrow else identity.copy()
    return identity


def bind_transport_identity(scope):
    """Follow the identity negotiated on connect, isolating each receive."""
    prepare_transport_identity(scope)
    state = scope["state"]

    def snapshot():
        return state["_tigrbl_transport_identity"].copy()

    return snapshot


def stream_correlation_id(correlations, stream_id):
    key = str(stream_id)
    correlation = correlations.get(key)
    if correlation is None:
        correlation = correlations[key] = _uuid_hex()
    return correlation


def webtransport_lane_identity(scope, message, carrier):
    """Resolve identity for one lane event without modifying its wire fields."""
    identity = dict(carrier)
    identity.pop("stream_id", None)
    identity.pop("stream_correlation_id", None)
    identity.pop("datagram_id", None)
    session = message.get("session_id")
    if session is not None and str(session) != identity.get("transport_session_id"):
        # An ASGI adapter with the canonical extension declares the owner.
        extensions = scope.get("extensions") or {}
        if isinstance(extensions, Mapping) and "tigr.transport_identity" in extensions:
            raise ValueError("WebTransport event belongs to another session")
    if "datagram_id" in message:
        identity["datagram_id"] = message["datagram_id"]
    elif "stream_id" in message:
        stream_id = message["stream_id"]
        state = scope["state"].setdefault("_tigrbl_stream_correlations", {})
        identity.update(stream_id=stream_id, stream_correlation_id=stream_correlation_id(state, stream_id))
    return identity


def invocation_identity(carrier, *, websocket=False, rpc_envelope=None, new_attempt=False):
    identity = carrier.copy() if type(carrier) is dict else dict(carrier)
    if new_attempt:
        identity.pop("attempt_id", None)
    if rpc_envelope is not None and "id" in rpc_envelope:
        identity["rpc_id"] = rpc_envelope["id"]
    if "invocation_id" not in identity and "attempt_id" not in identity:
        # A fresh session may need a trace UUID immediately before the span.
        needs_trace = "trace_id" not in identity
        text = _uuid_fields_and_span((4 if websocket else 2) + needs_trace)
        if needs_trace:
            identity["trace_id"] = text[-48:-16]
        identity["invocation_id"] = text[:32]
        identity["attempt_id"] = text[32:64]
        if websocket:
            identity["request_id"] = text[64:96]
            identity["correlation_id"] = text[96:128]
        if "span_id" in identity:
            identity["parent_span_id"] = identity["span_id"]
        identity["span_id"] = text[-16:]
        return identity
    if "invocation_id" not in identity:
        identity["invocation_id"] = _uuid_hex()
    if websocket:
        identity["request_id"] = _uuid_hex()
        identity["correlation_id"] = _uuid_hex()
    if "attempt_id" not in identity:
        identity["attempt_id"] = _uuid_hex()
        if "trace_id" not in identity:
            identity["trace_id"] = _uuid_hex()
        if "span_id" in identity:
            identity["parent_span_id"] = identity["span_id"]
        identity["span_id"] = urandom(8).hex()
    return identity
