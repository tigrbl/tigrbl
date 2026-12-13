"""Public protocol exports and operations belong to the facade."""

import pytest

from tigrbl_core._spec import BindingCapabilities, JsonCodecSpec, WebTransportBindingSpec
from tigrbl_kernel.application_protocol import link_session

CAPS = BindingCapabilities(
    ("ws", "wss", "webtransport"),
    ("client:bidirectional", "server:unidirectional", "client:unidirectional"),
    1200,
    True,
)


def test_public_json_codec_spec():
    from tigrbl import JsonCodecSpec as public

    assert public is JsonCodecSpec


@pytest.mark.asyncio
async def test_explicit_session_ops():
    from tigrbl import ops
    from tigrbl_kernel.stream_factory import StreamFactories

    ext = pytest.importorskip("tigrbl_subprotocol_agentbus")
    mapping = ext.registration()
    binding = WebTransportBindingSpec(subprotocols=(mapping,))
    plan = link_session(binding, CAPS).select([mapping.token])
    a, b = StreamFactories(plan), StreamFactories(plan)
    reserve = ops.stream("create_stream")
    ctx = {
        "scope": {"state": {"tigrbl.factories": a}},
        "payload": dict(
            request_id="r", role="control", instance="main", initiator="client"
        ),
    }
    await reserve.handler(ctx)
    assert "r" in a.pending and not b.pending
    await ops.stream("cancel_stream").handler({**ctx, "payload": {"request_id": "r"}})
    assert not a.pending
    assert (await ops.control("ping").handler({"payload": {}})) == {"type": "pong"}
