import asyncio

import pytest
import tigrbl_ops_control as control
from tigrbl_core._spec.hook_spec import HookSpec
from tigrbl_core._spec.hook_types import HookPhase


@pytest.mark.parametrize(
    "record",
    [
        {"type": "ack", "correlation_id": 0, "status": "accepted"},
        {"type": "nack", "correlation_id": "a", "code": "denied", "retryable": False},
        {"type": "error", "code": "invalid_record"},
        {"type": "pong", "correlation_id": "a"},
    ],
)
def test_control_dispatch(record):
    assert control.dispatch(control.dispatch_spec(), record) == record


@pytest.mark.parametrize(
    "record",
    [
        {},
        {"type": "ack", "correlation_id": "x"},
        {"type": "nack", "code": "denied"},
        {"type": "error", "code": ""},
        {"type": "ping", "id": True},
        {"type": "close_session"},
        {"type": "websocket.ping"},
    ],
)
def test_invalid_control(record):
    with pytest.raises(ValueError):
        control.dispatch(control.dispatch_spec(), record)


def test_op_is_internal_and_retains_hooks():
    hook = HookSpec(HookPhase.PRE_HANDLER, lambda ctx: None)
    op = control.operation("ping", hooks=(hook,))
    assert op.hooks == (hook,)
    assert not (op.expose_routes or op.expose_method or op.expose_rpc)
    assert asyncio.run(op.handler({"payload": {"id": 0}})) == {
        "type": "pong",
        "correlation_id": 0,
    }
    close = control.operation("close_session")
    assert asyncio.run(close.handler({"payload": {"code": "0"}})) == {
        "action": "close_session",
        "code": 0,
    }
    assert "close_session" not in dict(control.dispatch_spec().operations)
