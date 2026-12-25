"""Run a compiled WebSocket binding at its declared invocation boundary."""

import asyncio
from functools import partial

from tigrbl_atoms.atoms.ingress.identity import invocation_identity
from tigrbl_atoms.atoms.transport import asgi
from tigrbl_atoms.atoms.transport.record_stream import record_context
from tigrbl_atoms.atoms.transport.websocket_records import (
    SocketRecords,
    SocketSession,
    LogicalStream,
)


def session_entry(plan, channel):
    """A secure connection can serve a plain WS mount unless WSS owns the route."""
    entries = getattr(plan, "session_entries", {})
    proto, path = channel.protocol, channel.path
    for scheme in ("wss", "ws") if proto == "wss" else (proto,):
        entry = entries.get((scheme, path))
        if entry is not None:
            return entry
        bucket = plan.proto_indices.get(scheme, {})
        if path in bucket.get("exact", {}):
            return None
        for pattern, candidate in entries.get((scheme, None), ()):
            match = pattern.match(path)
            if match:
                channel.path_params.update(match.groupdict())
                return candidate
        if any(row["pattern"].match(path) for row in bucket.get("templated", ())):
            return None
    return None


def socket_route(plan, channel):
    bucket = plan.proto_indices.get(channel.protocol, {})
    row = bucket.get("exact_metadata", {}).get(channel.path)
    if row is None:
        for candidate in bucket.get("templated", ()):
            match = candidate["pattern"].match(channel.path)
            if match:
                row = candidate
                if "socket_binding" in row:
                    channel.path_params.update(match.groupdict())
                break
    return row if row and "socket_binding" in row else None


async def dispatch_socket(env, ctx, row, execute):
    channel = ctx["channel"]
    if not channel.state.get("connected"):
        raise ValueError("expected WebSocket connect")
    stream = SocketRecords(env, row)
    try:
        if not await stream.accept(channel):
            return
        ctx["temp"]["dispatch"]["path_params"] = dict(channel.path_params)
        if "transfer" in row:
            from .socket_transfers import serve_transfers
            await serve_transfers(stream, ctx, row["transfer"], execute)
        elif row["lifetime"] == "record":
            async for value in stream:
                current = record_context(ctx)
                current.update(
                    record=value, channel_message=stream.message, _record_stream=stream
                )
                current["temp"]["identity"] = invocation_identity(
                    ctx["temp"]["identity"], websocket=True
                )
                current["channel"].state["last_event"] = stream.message
                try:
                    await execute(current)
                finally:
                    await asgi.complete_channel(env, current)
        else:
            if row["lifetime"] == "session":
                ctx["session"] = SocketSession(
                    stream, stream.subprotocol, partial(run_streams, stream)
                )
            else:
                ctx["stream"] = stream
            ctx["temp"]["_long_lived"] = True
            channel.state["transport_sent"] = True
            await execute(ctx)
        await stream.finish()
    except Exception:
        await stream.finish(1011)
        raise
    finally:
        stream.release()
        await asgi.complete_channel(env, ctx)


async def run_streams(carrier, handler, *, unpack, pack, max_streams=16, capacity=16):
    """One carrier reader, one bounded inbox and task per logical stream."""
    if any(type(n) is not int or n < 1 for n in (max_streams, capacity)):
        raise ValueError("invalid logical stream bounds")
    lanes = {}
    tasks = {}
    lock = asyncio.Lock()

    async def write(key, value, final):
        async with lock:
            await carrier.send(pack(key, value, final))

    async def run(lane):
        await handler(lane)
        if not lane.ended:
            raise RuntimeError("logical handler returned before peer finish")
        await lane.finish()

    reader = asyncio.create_task(carrier.receive())
    try:
        while True:
            done, _ = await asyncio.wait(
                (reader, *tasks), return_when=asyncio.FIRST_COMPLETED
            )
            for task in done - {reader}:
                lanes.pop(tasks.pop(task))
                await task
            if reader not in done:
                continue
            try:
                record = reader.result()
            except StopAsyncIteration:
                return
            key, value, final = unpack(record)
            if type(key) not in (int, str) or key == "" or type(final) is not bool:
                raise ValueError("invalid logical stream envelope")
            lane = lanes.get(key)
            if lane is None:
                if len(lanes) >= max_streams:
                    raise BufferError("logical stream limit")
                lane = lanes[key] = LogicalStream(key, capacity, write)
                tasks[asyncio.create_task(run(lane))] = key
            if value is not None:
                lane.offer(value)
            if final:
                lane.end()
            reader = asyncio.create_task(carrier.receive())
    finally:
        for task in (reader, *tasks):
            task.cancel()
        await asyncio.gather(reader, *tasks, return_exceptions=True)
        for lane in lanes.values():
            lane.finished = True
            lane.end(discard=True)
