from dataclasses import dataclass

from tigrbl_core._spec import (
    ApplicationProtocolSpec,
    JsonCodecSpec,
    RecordSpec,
    SubprotocolSpec,
    WholeMessageFramingSpec,
)


@dataclass(frozen=True, slots=True)
class GraphQLTransportWsProtocolSpec(ApplicationProtocolSpec):
    name: str = "graphql-transport-ws"
    version: str = "1"
    record: RecordSpec = RecordSpec(JsonCodecSpec(), WholeMessageFramingSpec())


class GraphQLSession:
    """Subscription admission and lifecycle, independent of the executor."""

    def __init__(self):
        self.ready = False
        self.active = set()

    def receive(self, message):
        op = message["type"]
        if op == "connection_init":
            if self.ready:
                raise ValueError(4429)
            self.ready = True
            return {"type": "connection_ack"}
        if op == "ping":
            return {**message, "type": "pong"}
        if op == "pong":
            return None
        key = message.get("id")
        if not isinstance(key, str) or not key:
            raise ValueError(4400)
        if op == "complete":
            self.active.discard(key)
            return None
        if op != "subscribe":
            raise ValueError(4400)
        if not self.ready:
            raise ValueError(4401)
        if key in self.active:
            raise ValueError(4409)
        self.active.add(key)
        return None

    def close(self):
        self.active.clear()
        self.ready = False


def registration():
    return SubprotocolSpec("graphql-transport-ws", GraphQLTransportWsProtocolSpec())
