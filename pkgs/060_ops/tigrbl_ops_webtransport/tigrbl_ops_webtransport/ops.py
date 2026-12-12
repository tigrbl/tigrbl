"""Adapt shared application operations to the WebTransport command format."""

from collections.abc import Mapping

import tigrbl_ops_stream as streams
from tigrbl_ops_control import close_session as _close_session


def _normalize(payload):
    if not isinstance(payload, Mapping):
        raise TypeError("WebTransport operations require mapping payloads")
    body = dict(payload)
    if body.get("stream_id") is None:
        body["stream_id"] = body.get("lane_id")
    body.setdefault("initiator", body.get("opens", "client"))
    return body


def _command(body, intent):
    result = {"control_plane": "webtransport", **intent}
    if body.get("purpose") is not None:
        result["purpose"] = str(body["purpose"])
    framing = body.get("inner_framing") or body.get("framing")
    if framing is not None:
        result["inner_framing"] = str(framing)
    return result


async def _open(payload, opener):
    body = _normalize(payload)
    intent = await opener(body)
    direction = intent.pop("direction")
    lane = (
        "bidi_stream"
        if direction == "bidirectional"
        else f"unidi_{intent['initiator']}_stream"
    )
    return _command(body, dict(intent, stream_kind=lane, lane=lane))


async def open_stream(payload):
    return await _open(payload, streams.open_stream)


async def open_bidi_stream(payload):
    return await _open(payload, streams.open_bidi_stream)


async def open_unidi_stream(payload):
    return await _open(payload, streams.open_unidi_stream)


async def close_stream(payload):
    body = _normalize(payload)
    return _command(body, await streams.close_stream(body))


async def close_session(payload):
    body = _normalize(payload)
    intent = await _close_session(body)
    if body.get("stream_id") is not None:
        intent["stream_id"] = body["stream_id"]
    return _command(body, intent)
