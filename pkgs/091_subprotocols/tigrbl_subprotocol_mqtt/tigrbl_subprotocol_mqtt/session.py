"""Minimal MQTT 5 clean-start, no properties, QoS 0 server session."""

from tigrbl_ops_control import ping

from . import PacketReader


_HEARTBEAT_PACKETS = {"pong": b"\xd0\x00"}


def _take(data):
    if len(data) < 2:
        raise ValueError("truncated field")
    n = int.from_bytes(data[:2], "big")
    if n > len(data) - 2:
        raise ValueError("truncated field")
    field = data[2 : 2 + n].decode()
    if not field or "\x00" in field:
        raise ValueError("invalid string")
    return field, data[2 + n :]


class MqttSession:
    """Admission only. Applications authorize the client and route publications."""

    def __init__(self, authorize):
        self.reader = PacketReader()
        self.authorize = authorize
        self.client = None
        self.closed = False
        self.topics = set()

    def receive(self, data):
        responses = []
        publications = []
        for packet in self.reader.feed(data):
            if self.closed:
                raise ValueError("session closed")
            pos = 1
            while packet[pos] & 128:
                pos += 1
            body = packet[pos + 1 :]
            if self.client is None:
                if (
                    packet[0] != 16
                    or body[:8] != b"\x00\x04MQTT\x05\x02"
                    or body[10:11] != b"\x00"
                ):
                    raise ValueError("expected MQTT 5 clean start with no properties")
                client, rest = _take(body[11:])
                if rest or not self.authorize(client, "connect", None):
                    raise ValueError("connection denied")
                self.client = client
                responses.append(bytes.fromhex("20050000022400"))
            elif packet == b"\xc0\x00":
                reply = ping({})
                responses.append(_HEARTBEAT_PACKETS[reply["type"]])
            elif packet == b"\xe0\x00":
                self.closed = True
            elif packet[0] == 48:
                topic, rest = _take(body)
                if (
                    rest[:1] != b"\x00"
                    or "+" in topic
                    or "#" in topic
                    or not self.authorize(self.client, "publish", topic)
                ):
                    raise ValueError("invalid or denied publish")
                publications.append((topic, rest[1:]))
            elif packet[0] == 130:
                if body[:2] == b"\x00\x00" or body[2:3] != b"\x00":
                    raise ValueError("invalid SUBSCRIBE")
                topic, rest = _take(body[3:])
                if (
                    rest != b"\x00"
                    or "+" in topic
                    or "#" in topic
                    or not self.authorize(self.client, "subscribe", topic)
                ):
                    raise ValueError(
                        "only authorized exact QoS 0 subscriptions supported"
                    )
                self.topics.add(topic)
                responses.append(b"\x90\x04" + body[:2] + b"\x00\x00")
            else:
                raise ValueError("unsupported MQTT packet")
        return responses, publications
