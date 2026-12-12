from __future__ import annotations

from tigrbl_atoms.atoms.transport.websocket_unary import bind_unary_endpoint

import pytest

from tigrbl_kernel.models import PackedKernel
from tigrbl_runtime.executors.packed import PackedPlanExecutor
from tigrbl_runtime.executors.types import HotCtx, _Ctx


@pytest.mark.asyncio
async def test_websocket_fast_runner_accepts_before_waiting_for_payload() -> None:
    sent: list[dict[str, object]] = []
    receive_calls = 0

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    async def receive() -> dict[str, object]:
        nonlocal receive_calls
        receive_calls += 1
        if receive_calls == 1:
            return {"type": "websocket.connect"}
        assert sent and sent[0]["type"] == "websocket.accept"
        return {"type": "websocket.receive", "text": "hello"}

    async def endpoint(ws) -> None:
        assert ws.scope is scope
        text = await ws.receive_text()
        await ws.send_text(f"ws:{text}")
        await ws.close(code=1000)

    scope = {"type": "websocket", "path": "/ws/echo", "subprotocols": ["demo"]}
    executor = PackedPlanExecutor()
    packed = PackedKernel()
    from types import SimpleNamespace
    plan = SimpleNamespace(direct_session_runner=bind_unary_endpoint(endpoint))
    runner = executor._resolve_program_runner(packed, 0, plan)
    ctx = _Ctx()
    ctx.temp = {
        "hot_ctx": HotCtx(
            scope_type="websocket",
            path="/ws/echo",
            raw_scope=scope,
            raw_receive=receive,
            raw_send=send,
        )
    }

    await runner(ctx)

    assert [message["type"] for message in sent] == [
        "websocket.accept",
        "websocket.send",
        "websocket.close",
    ]


@pytest.mark.asyncio
async def test_websocket_fast_runner_does_not_hang_when_client_disconnects_before_payload() -> None:
    sent: list[dict[str, object]] = []
    receive_calls = 0

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    async def receive() -> dict[str, object]:
        nonlocal receive_calls
        receive_calls += 1
        if receive_calls == 1:
            return {"type": "websocket.connect"}
        return {"type": "websocket.disconnect", "code": 1001}

    async def endpoint(ws) -> None:
        try:
            await ws.receive_text()
        except RuntimeError:
            await ws.close(code=1001)

    scope = {"type": "websocket", "path": "/ws/echo", "subprotocols": ["demo"]}
    executor = PackedPlanExecutor()
    packed = PackedKernel()
    from types import SimpleNamespace
    plan = SimpleNamespace(direct_session_runner=bind_unary_endpoint(endpoint))
    runner = executor._resolve_program_runner(packed, 0, plan)
    ctx = _Ctx()
    ctx.temp = {
        "hot_ctx": HotCtx(
            scope_type="websocket",
            path="/ws/echo",
            raw_scope=scope,
            raw_receive=receive,
            raw_send=send,
        )
    }

    await runner(ctx)

    assert sent == [{"type": "websocket.accept"}]
