from dataclasses import dataclass

from tigrbl_core._spec import (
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
