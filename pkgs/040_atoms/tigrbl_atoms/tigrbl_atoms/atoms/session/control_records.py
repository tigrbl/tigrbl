"""Adapt session replies to persistent control records before carrier output."""

import json
from collections.abc import Mapping


from ..framing import jsonrpc_records

CONTROL_RECORD = jsonrpc_records.default_control_plan()
CONTROL_FRAME = CONTROL_RECORD.application.invocation


def session_writer(state, record, bind):
    """Keep a session-local writer scoped to the linked record contract."""
    if state is None:
        return bind()
    binding = state.get("_record_writer")
    if binding is None or binding[0] is not record:
        binding = state["_record_writer"] = (record, bind())
    return binding[1]


def control_reply(base, payload, *, ctx=None, state=None, writer=None):
    request_id = base.get("jsonrpc_request_id")
    temp = getattr(ctx, "temp", None)
    dispatch = temp.get("dispatch") if isinstance(temp, Mapping) else None
    if isinstance(dispatch, Mapping):
        request = dispatch.get("rpc") or dispatch.get("rpc_envelope")
        if isinstance(request, Mapping) and request.get("id") is not None:
            request_id = request["id"]
    if request_id is None and base.get("framing") != "jsonrpc":
        return None
    if writer is None:
        writer = session_writer(
            state, CONTROL_RECORD, jsonrpc_records.bind_jsonrpc_writer
        )
    return "jsonrpc", encode_control_reply(payload, request_id, writer)


def encode_control_reply(payload, request_id, writer):
    """Project a handler result or a legacy pre-encoded reply onto a control record."""
    if isinstance(payload, (bytes, bytearray, str)):
        if not isinstance(payload, str):
            raw = bytes(payload)
            if len(raw) >= 4 and int.from_bytes(raw[:4], "big") == len(raw) - 4:
                return raw
        payload = json.loads(payload)
        if not isinstance(payload, Mapping):
            raise TypeError("control replies must encode a JSON object")
    elif request_id is not None and not (
        isinstance(payload, Mapping) and payload.get("jsonrpc") == "2.0"
    ):
        # Keep the existing control wire order for byte-stable replies.
        payload = CONTROL_FRAME.result(payload, request_id, id_first=True)
    return writer(payload)


class DecodedRecordEvent(dict):
    """Internal projection. ASGI event keys cannot supply trusted decoded data."""

    __slots__ = ("body", "envelope")

    def __init__(self, event, body, envelope):
        super().__init__(event)
        self.body = self["data"] = body
        self.envelope = envelope


def project_control_record(event, stream_id, decoders, pending):
    """Preserve unframed peers and apply the persistent control record preset."""
    if event.get("framing") not in {None, "jsonrpc"}:
        pending.append(event)
        return
    data = event.get("data")
    if data is None:
        data = event.get("bytes")
    if not isinstance(data, (bytes, bytearray, memoryview)):
        pending.append(event)
        return
    raw = bytes(data)
    decoder = decoders.get(stream_id)
    if decoder is None and raw.lstrip().startswith((b"{", b"[")):
        # Compatibility for unframed peers while declared framed bindings
        # migrate. New peers must use uint32 big-endian record boundaries.
        pending.append(event)
        return
    if decoder is None and len(raw) >= 4:
        declared_size = int.from_bytes(raw[:4], "big")
        if declared_size > jsonrpc_records.DEFAULT_MAX_RECORD_BYTES:
            pending.append(event)
            return
    if decoder is None:
        decoder = jsonrpc_records.JsonRpcRecordDecoder()
        decoders[stream_id] = decoder
    more = event.get("more")
    records = decoder.feed_bodies(raw, final=more is False)
    if more is False:
        decoders.pop(stream_id, None)
    if len(records) == 1:
        body, record = records[0]
        projected = DecodedRecordEvent(event, body, record)
        projected.pop("bytes", None)
        projected["framing"] = "jsonrpc"
        projected["jsonrpc_complete"] = True
        projected["more"] = more is not False
        pending.append(projected)
        return
    for index, (body, record) in enumerate(records):
        projected = DecodedRecordEvent(event, body, record)
        projected.pop("bytes", None)
        projected["framing"] = "jsonrpc"
        projected["jsonrpc_complete"] = True
        projected["more"] = more is not False or index < len(records) - 1
        pending.append(projected)


def control_envelope(message: Mapping) -> Mapping | None:
    payload = message.get("data")
    if isinstance(message, DecodedRecordEvent) and payload is message.body:
        return message.envelope
    if payload is None:
        payload = message.get("bytes")
    if isinstance(payload, (bytes, bytearray, memoryview)):
        try:
            payload = CONTROL_RECORD.codec.decode(bytes(payload))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
    elif isinstance(payload, str):
        try:
            payload = CONTROL_RECORD.codec.decode(payload.encode())
        except json.JSONDecodeError:
            return None
    return payload if isinstance(payload, Mapping) else None
