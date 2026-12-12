from dataclasses import dataclass

from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    SubprotocolSpec,
)


@dataclass(frozen=True, slots=True)
class MoqtProtocolSpec(ApplicationProtocolSpec):
    """Pinned negotiation identity. No generic record mapping for MOQT."""

    name: str = "moqt"
    version: str = "23"

    def __post_init__(self):
        if self.version != "23" or self.record or self.session:
            raise ValueError("unsupported MOQT revision or record mapping")


def registration():
    return SubprotocolSpec("moqt-23", MoqtProtocolSpec())
