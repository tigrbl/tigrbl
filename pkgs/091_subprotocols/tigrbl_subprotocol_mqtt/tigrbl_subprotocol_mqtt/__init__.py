from dataclasses import dataclass

from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    BytesCodecSpec,
    RecordSpec,
    SubprotocolSpec,
    WholeMessageFramingSpec,
)


@dataclass(frozen=True, slots=True)
class MqttProtocolSpec(ApplicationProtocolSpec):
    name: str = "mqtt"
    version: str = "5.0"
    record: RecordSpec = RecordSpec(BytesCodecSpec(), WholeMessageFramingSpec())


class PacketReader:
    """Reassemble MQTT packets from successive binary WS message bodies."""

    def __init__(self, limit=1048576):
        self.limit = limit
        self.pending = bytearray()

    def feed(self, chunk):
        self.pending.extend(chunk)
        out = []
        while self.pending:
            length = 0
            for i in range(1, 5):
                if len(self.pending) <= i:
                    return out
                b = self.pending[i]
                length |= (b & 127) << (7 * (i - 1))
                if b < 128:
                    if not b and i > 1:
                        raise ValueError("noncanonical remaining length")
                    break
            else:
                raise ValueError("invalid remaining length")
            end = 1 + i + length
            if end > self.limit:
                raise ValueError("packet too large")
            if len(self.pending) < end:
                return out
            out.append(bytes(self.pending[:end]))
            del self.pending[:end]
        return out


def registration():
    return SubprotocolSpec("mqtt", MqttProtocolSpec())
