from dataclasses import dataclass

import tigrbl_ops_control as control
from tigrbl_ops_stream import StreamOperations
from tigrbl_core._spec import (
    DispatchSpec,
    ApplicationProtocolSpec,
    DatagramFramingSpec,
    FixedLayoutCodecSpec,
    FixedLayoutFieldSpec,
    JsonCodecSpec,
    LengthPrefixedFramingSpec,
    ProtocolDatagramSpec,
    ProtocolSessionSpec,
    ProtocolStreamSpec,
    RecordSpec,
    StreamFactorySpec,
    SubprotocolSpec,
)

PULSE = FixedLayoutCodecSpec(
    fields=tuple(
        FixedLayoutFieldSpec(k, t)
        for k, t in (
            ("sequence", "uint32"),
            ("timestamp_us", "uint64"),
            ("duration_ms", "uint16"),
            ("intensity", "uint8"),
            ("actuator", "uint8"),
        )
    )
)


@dataclass(frozen=True, slots=True)
class HapticsProtocolSpec(ApplicationProtocolSpec):
    name: str = "haptics"
    version: str = "1"
    dispatch: DispatchSpec = control.dispatch_spec()
    session: ProtocolSessionSpec = ProtocolSessionSpec(
        streams=(
            StreamFactorySpec(
                ProtocolStreamSpec(
                    "control",
                    "bidirectional",
                    RecordSpec(JsonCodecSpec(), LengthPrefixedFramingSpec()),
                    "first_bidi",
                ),
                "client",
                "on_connect",
            ),
        ),
        datagrams=(
            ProtocolDatagramSpec("pulse", RecordSpec(PULSE, DatagramFramingSpec(16))),
        ),
    )


def registration():
    return SubprotocolSpec("haptics.v1", HapticsProtocolSpec())


async def receive_control(factories, stream_id, data, *, invoke=None, final=False):
    """Process decoded control records only on the negotiated control stream."""
    if factories.plan.protocol.name != "haptics":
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
