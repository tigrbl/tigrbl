"""Single ASGI reader with bounded per-stream operation continuations."""

import asyncio
from types import SimpleNamespace
from time import monotonic

from tigrbl_atoms.atoms.transport import asgi
from tigrbl_atoms.atoms.transport.asgi._asgi_send import _send_webtransport_payload
from tigrbl_atoms.atoms.transport.asgi_channel import STREAM_TERMINATION_EVENTS
from tigrbl_atoms.atoms.transport.record_stream import (
    RecordStream,
    RawByteStream,
    StreamInbox,
    bind_stream_chunk,
    record_context,
)

from .stream_factory import StreamFactories


async def dispatch_streams(env, routes, receive, execute):
    rows = tuple(routes.values())
    plan = SimpleNamespace(
        pipelines={r["factory"].stream.name: r["pipeline_plan"] for r in rows if "pipeline_plan" in r},
        factories={r["factory"].stream.name: r["factory"] for r in rows},
        records={r["factory"].stream.name: r["record_plan"] for r in rows},
    )
    factories = StreamFactories(plan)
    state = env.scope.setdefault("state", {})
    previous = state.get("tigrbl.factories")
    state["tigrbl.factories"] = factories
    streams = {}
    tasks = {}
    retiring = set()
    overloaded = {}  # Stream ID -> whether the peer has sent FIN.
    reader = None
    closing = False
    inbox = StreamInbox(rows[0]["factory"].max_concurrent)
    owner = rows[0]["lifetime"] == "session"
    exclusive = rows[0].get("exclusive", False)
    bind_record = getattr(receive, "bind_record", None)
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
        except asyncio.CancelledError:
            if stream.stream_id in overloaded and not closing:
                await stream.finish()
            raise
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

    def retire(sid):
        # A peer reset may trigger asynchronous handler cleanup. Keep its task
        # owned by the session without stalling the only ASGI reader.
        task = tasks.pop(sid, None)
        if task is None:
            return
        retiring.add(task)

        def reaped(finished):
            retiring.discard(finished)
            if sid in overloaded:
                streams.pop(sid, None)
                if overloaded[sid]:
                    del overloaded[sid]
            if not finished.cancelled():
                finished.exception()

        task.add_done_callback(reaped)
        task.cancel()

    async def pump(event):
        sid = event.get("stream_id")
        kind = event["type"]
        if kind in STREAM_TERMINATION_EVENTS:
            await receive(event)
            stream = streams.pop(sid, None)
            if stream:
                stream.abort()
            overloaded.pop(sid, None)
            retire(sid)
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
        if sid in overloaded:
            # The local send direction is finished. Drain in-flight peer data
            # until its FIN without reopening the stream or growing its queue.
            if not event["more"]:
                if sid in streams:
                    overloaded[sid] = True
                else:
                    del overloaded[sid]
            return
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
            policy = row.get("transfer")
            if policy is None:
                stream = streams[sid] = RecordStream(
                    env, ctx, event, factories, row["capacity"]
                )
            else:
                stream = streams[sid] = RawByteStream(
                    env, ctx, event, factories, row["capacity"], policy
                )
            if exclusive:
                stream.pull = pull
            if owner:
                stream.on_close = streams.pop
                inbox.offer(stream)
            elif not exclusive and row["lifetime"] == "stream":
                start(sid, run_stream(stream, row, ctx, event))
            elif bind_record and not stream.observed:
                stream.receive_record = bind_record(stream)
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
                if stream.receive_record is not None:
                    ctx = stream.receive_record(event)
                else:
                    ctx = await receive(event)
            else:
                await stream.observe(event)
        # Don't wake a consumer just to suspend it on a partial first record.
        if row["lifetime"] == "record" and sid not in tasks and (values or final):
            start(sid, run_stream(stream, row, None, None))
        for value in values:
            if row["lifetime"] == "record":
                item = (value, event, ctx if len(values) == 1 else record_context(ctx))
            else:
                item = value
            if not exclusive and stream.full():
                await asyncio.sleep(0)
                if (
                    stream.full()
                    and stream.bidi
                    and not owner
                    and row["factory"].max_concurrent > 1
                ):
                    # This adapter supports FIN, but has no wire reset.
                    # Finish only the overloaded lane and reclaim its worker.
                    if len(overloaded) >= row["factory"].max_concurrent:
                        raise BufferError("too many overloaded streams")
                    overloaded[sid] = final
                    retire(sid)
                    return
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
            try:
                outcome = await reader
            except asyncio.CancelledError:
                # A completed owner or a failed worker stops the reader. Never
                # consume cancellation of the application task itself.
                if asyncio.current_task().cancelling():
                    raise
                outcome = None
            inbox.end()
            if tasks:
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
        pending = []
        for task in (*tasks.values(), reader):
            if task is None:
                continue
            if not task.done():
                pending.append(task)
            elif not task.cancelled():
                task.exception()
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if retiring:
            for task in retiring:
                task.cancel()
            await asyncio.gather(*retiring, return_exceptions=True)
        for stream in tuple(streams.values()):
            stream.abort()
        factories.close()
        if previous is None:
            state.pop("tigrbl.factories", None)
        else:
            state["tigrbl.factories"] = previous
