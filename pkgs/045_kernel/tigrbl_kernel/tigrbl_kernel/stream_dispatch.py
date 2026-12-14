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
    bind_stream_chunk,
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
    exclusive = rows[0].get("exclusive", False)
    disconnected = None
    pulling = False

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
        event, data = bind_stream_chunk(event, session_id)
        stream = streams.get(sid)
        if stream is not None and stream.closed:
            raise ValueError("reused stream ID")
        opening = stream is None
        defer_context = False
        if opening:
            if exclusive and streams:
                raise ValueError("concurrent stream on exclusive binding")
            ctx = await receive(event)
            factory = row["factory"]
            role = factory.stream.name
            now = monotonic()
            factories.reserve(sid, role, str(sid), initiator="client", now=now)
            factories.attach(sid, sid, now=now)
            stream = streams[sid] = RecordStream(
                env, ctx, event, factories, row["capacity"]
            )
            if exclusive:
                stream.pull = pull
            if owner:
                stream.on_close = streams.pop
                inbox.offer(stream)
            elif not exclusive:
                start(sid, run_stream(stream, row, ctx, event))
        elif stream.ended or stream.bidi != (lane == "bidi_stream"):
            raise ValueError("invalid stream continuation")
        elif row["lifetime"] == "record":
            # Observers see every fragment before decoding. Otherwise allocate
            # an operation context only for events that complete a record.
            defer_context = not stream.observed and stream.bound_chunk(event)
            if not defer_context:
                ctx = await receive(event)
        else:
            await stream.observe(event)
        final = event.get("more") is False
        values = stream.feed(data, final=final)
        if defer_context:
            if values:
                ctx = await receive(event)
            else:
                await stream.observe(event)
        for value in values:
            if row["lifetime"] == "record":
                item = (value, event, ctx if len(values) == 1 else record_context(ctx))
            else:
                item = value
            if not exclusive and stream.full():
                await asyncio.sleep(0)
            stream.offer(item)
        if final:
            stream.flow.receive_finished = True
            stream.end()
            if not exclusive and (
                owner or len(factories.active) >= row["factory"].max_concurrent
            ):
                # Yield only under pressure. The reader yields at disconnect too.
                await asyncio.sleep(0)
        if opening and exclusive and not owner:
            try:
                await run_stream(stream, row, ctx, event)
            finally:
                streams.pop(sid, None)

    async def pull():
        nonlocal disconnected, pulling
        if exclusive:
            if pulling:
                raise RuntimeError("concurrent exclusive reads")
            pulling = True
            try:
                event = await env.receive()
            finally:
                pulling = False
        else:
            event = await env.receive()
        if event.get("session_id", session_id) != session_id:
            raise ValueError("foreign WebTransport session")
        if event["type"] == "webtransport.disconnect":
            disconnected = event
            if exclusive:
                inbox.end(discard=True)
                for stream in tuple(streams.values()):
                    stream.abort()
            return
        await pump(
            event if "session_id" in event else dict(event, session_id=session_id)
        )

    async def read_events():
        while disconnected is None:
            await pull()
        return disconnected

    try:
        connect = await env.receive()
        if connect["type"] != "webtransport.connect":
            raise ValueError("expected WebTransport connect")
        initial = await receive(connect)
        session_id = connect.get("session_id", env.scope.get("session_id"))
        if session_id is None:
            raise ValueError("missing WebTransport session identity")
        await _send_webtransport_payload(env, initial, None)
        if exclusive:
            if owner:
                inbox.pull = pull
                await invoke(initial, connect, session=inbox)
                outcome = disconnected
            else:
                outcome = await read_events()
        else:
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
        inbox.end(discard=True)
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
