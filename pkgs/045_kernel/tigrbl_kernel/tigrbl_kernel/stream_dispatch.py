"""Single ASGI reader with bounded per-stream operation continuations."""

import asyncio
from types import SimpleNamespace
from time import monotonic

from tigrbl_atoms.atoms.transport import asgi
from tigrbl_atoms.atoms.transport.asgi._asgi_send import _send_webtransport_payload
from tigrbl_atoms.atoms.transport.asgi_channel import STREAM_TERMINATION_EVENTS
from tigrbl_atoms.atoms.transport.record_stream import (
    RecordStream,
    StreamInbox,
    record_context,
)

from .stream_factory import StreamFactories


async def dispatch_streams(env, routes, receive, execute):
    rows = tuple(routes.values())
    plan = SimpleNamespace(
        factories={r["factory"].stream.name: r["factory"] for r in rows},
        records={r["factory"].stream.name: r["record_plan"] for r in rows},
    )
    factories = StreamFactories(plan)
    state = env.scope.setdefault("state", {})
    previous = state.get("tigrbl.factories")
    state["tigrbl.factories"] = factories
    streams = {}
    tasks = {}
    reader = None
    closing = False
    inbox = StreamInbox(rows[0]["factory"].max_concurrent)
    owner = rows[0]["lifetime"] == "session"

    async def invoke(ctx, event, **values):
        ctx.update(values)
        if "_record_stream" not in values:
            ctx["temp"]["_long_lived"] = True
            ctx["channel"].state["transport_sent"] = True
        try:
            await execute(ctx, event)
        finally:
            await asgi.complete_channel(env, ctx)

    async def run_stream(stream, row, ctx, event):
        try:
            if row["lifetime"] == "stream":
                await invoke(ctx, event, stream=stream)
            else:
                async for value, message, current in stream:
                    await invoke(current, message, record=value, _record_stream=stream)
            await stream.finish()
        finally:
            stream.abort()

    def start(key, work):
        task = tasks[key] = asyncio.create_task(work)

        def done(finished):
            if closing or tasks.get(key) is not finished:
                return
            if key is None or finished.cancelled() or finished.exception() is not None:
                reader.cancel()
            else:
                tasks.pop(key, None)
                streams.pop(key, None)

        task.add_done_callback(done)

    async def pump(event):
        sid = event.get("stream_id")
        kind = event["type"]
        if kind in STREAM_TERMINATION_EVENTS:
            await receive(event)
            stream = streams.pop(sid, None)
            if stream:
                stream.abort()
            task = tasks.pop(sid, None)
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return
        if (
            kind != "webtransport.stream.receive"
            or type(sid) not in (int, str)
            or sid == ""
        ):
            raise ValueError("expected a stream event")
        lane = (
            "bidi_stream"
            if event.get("stream_direction", "bidi") == "bidi"
            else "unidi_client_stream"
        )
        row = routes.get(lane)
        if row is None:
            raise ValueError("unsupported stream lane")
        event = dict(event, framing="bytes")
        data = event.get("data", event.get("bytes", b""))
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError("expected stream bytes")
        stream = streams.get(sid)
        if stream is not None and stream.closed:
            raise ValueError("reused stream ID")
        if stream is None:
            ctx = await receive(event)
            factory = row["factory"]
            role = factory.stream.name
            now = monotonic()
            factories.reserve(sid, role, str(sid), initiator="client", now=now)
            factories.attach(sid, sid, now=now)
            stream = streams[sid] = RecordStream(
                env, ctx, event, factories, row["capacity"]
            )
            if owner:
                stream.on_close = streams.pop
                inbox.queue.put_nowait(stream)
            else:
                start(sid, run_stream(stream, row, ctx, event))
        elif stream.ended or stream.bidi != (lane == "bidi_stream"):
            raise ValueError("invalid stream continuation")
        elif row["lifetime"] == "record":
            ctx = await receive(event)
        else:
            await stream.observe(event)
        final = event.get("more") is False
        values = factories.feed(sid, data, final=final)
        for value in values:
            if row["lifetime"] == "record":
                item = (value, event, ctx if len(values) == 1 else record_context(ctx))
            else:
                item = value
            if stream.queue.full():
                await asyncio.sleep(0)
            if stream.queue.full():
                raise BufferError("stream receive queue exhausted")
            stream.queue.put_nowait(item)
        if final:
            factories.states[sid].receive_finished = True
            stream.end()
            # Let a completed stream return its factory slot before the next open.
            await asyncio.sleep(0)

    async def read_events():
        while True:
            event = await env.receive()
            if event.get("session_id", session_id) != session_id:
                raise ValueError("foreign WebTransport session")
            if event["type"] == "webtransport.disconnect":
                return event
            await pump(dict(event, session_id=session_id))

    try:
        connect = await env.receive()
        if connect["type"] != "webtransport.connect":
            raise ValueError("expected WebTransport connect")
        initial = await receive(connect)
        session_id = connect.get("session_id", env.scope.get("session_id"))
        if session_id is None:
            raise ValueError("missing WebTransport session identity")
        await _send_webtransport_payload(env, initial, None)
        if owner:
            start(None, invoke(initial, connect, session=inbox))
        reader = asyncio.create_task(read_events())
        outcome = (await asyncio.gather(reader, return_exceptions=True))[0]
        if isinstance(outcome, BaseException) and not isinstance(
            outcome, asyncio.CancelledError
        ):
            raise outcome
        inbox.end()
        await asyncio.sleep(0)
        for task in tuple(tasks.values()):
            if task.done():
                await task
        disconnect = (
            outcome
            if isinstance(outcome, dict)
            else dict(type="webtransport.disconnect", session_id=session_id, code=0)
        )
        end = await receive(disconnect)
        await asgi.send_transport_via_channel(env, end)
        await asgi.complete_channel(env, end)
    finally:
        closing = True
        pending = [task for task in (*tasks.values(), reader) if task is not None]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for stream in tuple(streams.values()):
            stream.abort()
        factories.close()
        if previous is None:
            state.pop("tigrbl.factories", None)
        else:
            state["tigrbl.factories"] = previous
