import json
from dataclasses import dataclass

import tigrbl_ops_control as control
from tigrbl_ops_stream import StreamOperations
from tigrbl_core._spec import (
    DispatchSpec,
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
    StreamRecordFramingSpec,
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
    raw = RecordSpec(BytesCodecSpec(), StreamRecordFramingSpec())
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
    dispatch: DispatchSpec = control.dispatch_spec()
    session: ProtocolSessionSpec = _session()


def registration():
    return SubprotocolSpec("agentbus.v1", AgentBusProtocolSpec())


async def receive_control(factories, stream_id, data, *, invoke=None, final=False):
    """Process decoded control records only on the negotiated control stream."""
    if factories.plan.protocol.name != "agentbus":
        raise ValueError("wrong application protocol")
    spec = factories.plan.protocol.dispatch

    async def dispatch(record):
        if invoke is None:
            return control.dispatch(spec, record)
        return await invoke(control.resolve(spec, record), record)

    return await StreamOperations(factories).receive(
        stream_id,
        data,
        role="control",
        final=final,
        dispatch=dispatch,
    )
