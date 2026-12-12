import pytest
from tigrbl_subprotocol_mqtt.session import MqttSession


def test_clean_qos_zero():
    s = MqttSession(lambda client, action, topic: client == "a")
    connect = bytes.fromhex("100e00044d5154540502000000000161")
    assert s.receive(connect[:3]) == ([], [])
    assert s.receive(connect[3:])[0] == [bytes.fromhex("20050000022400")]
    assert s.receive(bytes.fromhex("820700010000017800"))[0] == [
        bytes.fromhex("900400010000")
    ]
    assert s.receive(bytes.fromhex("30050001780061c000")) == (
        [b"\xd0\x00"],
        [("x", b"a")],
    )
    s.receive(b"\xe0\x00")
    assert s.closed
    with pytest.raises(ValueError):
        MqttSession(lambda *_: False).receive(connect)
