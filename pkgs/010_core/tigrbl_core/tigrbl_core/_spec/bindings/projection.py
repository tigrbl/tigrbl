from __future__ import annotations

from dataclasses import dataclass

from ..framing.compatibility import framing_kind, framing_spec_name
from .binding_spec import TransportBindingSpec
from .exchange import normalize_exchange
from .http_spec import (
    HTTPBindingSpec,
    HttpJsonRpcBindingSpec,
    HttpJsonRpcProtocolBindingSpec,
    HttpRestBindingSpec,
    HttpRestProtocolBindingSpec,
    HttpStreamBindingSpec,
    SseBindingSpec,
)
from .message_spec import DatagramBindingSpec, MessageBindingSpec
from .normalization import canonical_binding_kind
from .profiles import (
    derive_session_metadata_for_framing,
    derive_websocket_subprotocol_for_framing,
    webtransport_lane_for_profile,
    webtransport_runtime_family,
)
from .websocket_spec import (
    WebSocketBindingSpec,
    WebSocketProtocolBindingSpec,
    WsBindingSpec,
)
from .webtransport_spec import WebTransportBindingSpec, WebTransportProtocolBindingSpec


@dataclass(frozen=True, slots=True)
class BindingEventKey:
    family: str
    family_code: int


def project_binding_runtime_metadata(
    binding: TransportBindingSpec,
) -> dict[str, object]:
    proto = canonical_binding_kind(binding)
    exchange = normalize_exchange(getattr(binding, "exchange", None))
    framing_obj = getattr(binding, "framing", None)
    framing = framing_kind(framing_obj)
    inner_framing = getattr(binding, "inner_framing", None)
    inner_framing_kind = framing_kind(inner_framing)
    family = _binding_family(binding)
    _validate_binding_exchange(family, exchange)
    metadata: dict[str, object] = {
        "proto": proto,
        "exchange": exchange,
        "framing": framing,
        "framing_kind": framing,
        "framing_spec": framing_spec_name(framing_obj),
        "family": family,
        "subevents": _binding_subevents(family),
    }
    if isinstance(binding, WebTransportProtocolBindingSpec):
        metadata["lane"] = "session"
        metadata["framing"] = ""
        metadata["framing_kind"] = ""
        metadata["framing_spec"] = ""
        if binding.control_stream is not None:
            control = binding.control_stream
            metadata["control_stream"] = {
                "name": control.name,
                "kind": control.kind,
                "opens": control.opens,
                "purpose": control.purpose,
                "framing": framing_kind(control.framing),
                "framing_spec": framing_spec_name(control.framing),
            }
        metadata["streams"] = tuple(
            {
                "name": stream.name,
                "kind": stream.kind,
                "purpose": stream.purpose,
                "framing": framing_kind(stream.framing),
                "framing_spec": framing_spec_name(stream.framing),
            }
            for stream in binding.streams
        )
        metadata["datagrams"] = tuple(
            {
                "name": datagram.name,
                "purpose": datagram.purpose,
                "framing": framing_kind(datagram.framing),
                "framing_spec": framing_spec_name(datagram.framing),
            }
            for datagram in binding.datagrams
        )
    elif isinstance(binding, WebTransportBindingSpec):
        metadata["lane"] = binding.lane or webtransport_lane_for_profile(
            binding.profile
        )
        metadata["framing"] = ""
        metadata["framing_kind"] = ""
        metadata["framing_spec"] = ""
        metadata["inner_framing"] = inner_framing_kind
        metadata["inner_framing_spec"] = framing_spec_name(inner_framing)
        if metadata["lane"] == "bidi_stream":
            metadata["direction"] = "bidirectional"
        elif metadata["lane"] == "unidi_client_stream":
            metadata["stream_initiator"] = "client"
            metadata["direction"] = "client_to_server"
        elif metadata["lane"] == "unidi_server_stream":
            metadata["stream_initiator"] = "server"
            metadata["direction"] = "server_to_client"
    elif family == "stream" and proto in {"http.stream", "https.stream"}:
        if exchange == "client_stream":
            metadata["carrier_kind"] = "http_request_body"
            metadata["stream_initiator"] = "client"
            metadata["direction"] = "client_to_server"
        elif exchange == "server_stream":
            metadata["carrier_kind"] = "http_response_body"
            metadata["stream_initiator"] = "server"
            metadata["direction"] = "server_to_client"
    if isinstance(binding, WebSocketProtocolBindingSpec):
        derived = derive_websocket_subprotocol_for_framing(binding.framing)
        if derived is not None:
            metadata["websocket_subprotocol"] = derived
    elif proto in {"ws", "wss"}:
        metadata.update(
            derive_session_metadata_for_framing(
                binding_kind=proto,
                framing=framing_obj,
                subprotocols=tuple(getattr(binding, "subprotocols", ()) or ()),
            )
        )
    metadata.update(protocol_metadata(binding))
    return metadata


def compile_binding_event_key(binding: TransportBindingSpec) -> BindingEventKey:
    family = str(project_binding_runtime_metadata(binding)["family"])
    codes = {
        "request": 10,
        "request_response": 10,
        "rpc": 10,
        "stream": 20,
        "event_stream": 20,
        "session": 30,
        "transport": 30,
        "message": 40,
        "socket": 40,
        "datagram": 50,
    }
    return BindingEventKey(family=family, family_code=codes[family])


def _binding_family(binding: TransportBindingSpec) -> str:
    if isinstance(binding, HttpRestProtocolBindingSpec):
        return "request"
    if isinstance(binding, HttpJsonRpcProtocolBindingSpec):
        return "request"
    if isinstance(binding, WebSocketProtocolBindingSpec):
        return "message"
    if isinstance(binding, WebTransportProtocolBindingSpec):
        return "session"
    if isinstance(binding, HTTPBindingSpec):
        if binding.profile == "stream":
            return "stream"
        if binding.profile == "sse":
            return "stream"
        return "request"
    if isinstance(binding, WebSocketBindingSpec):
        return "message"
    if isinstance(binding, HttpRestBindingSpec):
        return "request"
    if isinstance(binding, HttpJsonRpcBindingSpec):
        return "request"
    if isinstance(binding, HttpStreamBindingSpec):
        return "stream"
    if isinstance(binding, SseBindingSpec):
        return "stream"
    if isinstance(binding, WsBindingSpec):
        return "message"
    if isinstance(binding, WebTransportBindingSpec):
        return webtransport_runtime_family(binding.lane or binding.profile)
    if isinstance(binding, MessageBindingSpec):
        return "message"
    if isinstance(binding, DatagramBindingSpec):
        return "datagram"
    return "request_response"


def _binding_subevents(family: str) -> tuple[str, ...]:
    subevents = {
        "request": ("request.received", "response.emit"),
        "request_response": ("request.received", "response.sent"),
        "rpc": ("rpc.request", "rpc.response"),
        "stream": ("stream.open", "stream.message", "stream.close"),
        "event_stream": (
            "event_stream.open",
            "event_stream.event",
            "event_stream.close",
        ),
        "session": ("session.open", "session.close"),
        "socket": ("socket.open", "socket.message", "socket.close"),
        "transport": ("transport.open", "transport.datagram", "transport.close"),
        "message": ("message.received", "message.processed"),
        "datagram": ("datagram.received", "datagram.ack"),
    }
    return subevents[family]


def _validate_binding_exchange(family: str, exchange: str) -> None:
    allowed = {
        "request": {"request_response"},
        "request_response": {"request_response"},
        "rpc": {"request_response"},
        "stream": {"server_stream", "client_stream", "bidirectional_stream"},
        "event_stream": {"server_stream"},
        "socket": {"bidirectional_stream"},
        "session": {"bidirectional_stream"},
        "transport": {"bidirectional_stream"},
        "message": {"fire_and_forget", "bidirectional_stream"},
        "datagram": {"fire_and_forget", "bidirectional_stream"},
    }
    if exchange not in allowed[family]:
        raise ValueError(
            f"invalid exchange {exchange!r} for binding family {family!r}; "
            "expected canonical family exchange"
        )


def protocol_metadata(binding):
    """Preserve token spelling and constituent plans in compiled descriptors."""
    mappings = tuple(
        item for item in getattr(binding, "subprotocols", ()) if hasattr(item, "token")
    )
    protocol = getattr(binding, "protocol", None)
    policy = getattr(binding, "negotiation", None)
    if not mappings and not protocol and not policy:
        return {}
    result = {}
    if mappings:
        result["subprotocols"] = tuple(m.token for m in mappings)
        result["application_protocols"] = {
            m.token: m.protocol.to_dict() for m in mappings
        }
    if protocol:
        result["application_protocol"] = protocol.to_dict()
    if policy:
        result["negotiation"] = policy.to_dict()
    return result
