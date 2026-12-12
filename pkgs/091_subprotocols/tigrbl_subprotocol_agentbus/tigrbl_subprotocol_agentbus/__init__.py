import json
from dataclasses import dataclass

from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    BytesCodecSpec,
    DatagramFramingSpec,
    JsonCodecSpec,
    LengthPrefixedFramingSpec,
    ProtocolDatagramSpec,
    ProtocolSessionSpec,
    ProtocolStreamSpec,
    RecordSpec,
    StreamFactorySpec,
    StreamFramingSpec,
    SubprotocolSpec,
)


def encode_legacy(envelope):
    """Browser demo writes a JSON string containing the JSON envelope."""
    return json.dumps(
        json.dumps(envelope, separators=(",", ":")), separators=(",", ":")
    ).encode()


def decode_legacy(payload):
    value = json.loads(payload)
    if isinstance(value, str):
        value = json.loads(value)
    if (
        not isinstance(value, dict)
        or not {"kind", "session_id", "stream_id", "body"} <= value.keys()
    ):
        raise ValueError("invalid AgentBus envelope")
    return value


def _session():
    record = RecordSpec(JsonCodecSpec(), LengthPrefixedFramingSpec())
    raw = RecordSpec(BytesCodecSpec(), StreamFramingSpec())
    return ProtocolSessionSpec(
        streams=(
            StreamFactorySpec(
                ProtocolStreamSpec("control", "bidirectional", record, "first_bidi"),
                "client",
                "on_connect",
            ),
            StreamFactorySpec(
                ProtocolStreamSpec("work", "bidirectional", record, "announcement"),
                "client",
                "per_invocation",
                32,
                "agent.final",
            ),
            StreamFactorySpec(
                ProtocolStreamSpec("upload", "unidirectional", raw, "announcement"),
                "client",
                "per_transfer",
                8,
            ),
            StreamFactorySpec(
                ProtocolStreamSpec("artifact", "unidirectional", raw, "announcement"),
                "server",
                "per_transfer",
                8,
            ),
        ),
        datagrams=(
            ProtocolDatagramSpec(
                "presence", RecordSpec(JsonCodecSpec(), DatagramFramingSpec())
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class AgentBusProtocolSpec(ApplicationProtocolSpec):
    name: str = "agentbus"
    version: str = "1"
    session: ProtocolSessionSpec = _session()


def registration():
    return SubprotocolSpec("agentbus.v1", AgentBusProtocolSpec())
