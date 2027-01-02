from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event

import pytest

from tigrbl_engine_mempubsub import pubsub


@pytest.fixture
def blocked_publisher(monkeypatch):
    waiting = Event()

    class ObservedCondition(Condition):
        def wait(self, timeout=None):
            # The publisher still holds the queue lock here. A receive or close
            # cannot acquire it until the real wait has registered the waiter.
            waiting.set()
            return super().wait(timeout)

    monkeypatch.setattr(pubsub, "Condition", ObservedCondition)
    hub = pubsub.PubSubHub(max_backlog_per_sub=1, drop_policy="block")
    subscription = hub.subscribe("events")
    assert hub.publish("events", "first") == 1

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(hub.publish, "events", "second", timeout=10)
        try:
            assert waiting.wait(timeout=2)
            yield subscription, pending
        finally:
            subscription.close()


def test_receive_releases_a_blocked_publisher(blocked_publisher):
    subscription, pending = blocked_publisher
    assert subscription.recv(timeout=0) == "first"
    assert pending.result(timeout=2) == 1
    assert subscription.recv(timeout=0) == "second"


def test_close_releases_a_blocked_publisher_without_delivery(blocked_publisher):
    subscription, pending = blocked_publisher
    subscription.close()
    assert pending.result(timeout=2) == 0
