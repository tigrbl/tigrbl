"""Exercise replay-only coverage through the app's ASGI gateway."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

from httpx import ASGITransport, AsyncClient
from tigrbl_atoms.atoms.framing import WebTransportRecordDecoder, encode_jsonrpc_record

from replay_items import load_replay


async def exchange(app, scope, messages, disconnect):
    pending = iter(messages)
    sent = []

    async def receive():
        return next(pending, disconnect)

    async def send(message):
        sent.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    return sent


async def probe(app):
    bootstrap = sys.modules["replay_surface_fixture"]
    results = {}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        static = await client.get("/assets/probe.txt")
        assert static.status_code == 200, static.text
        assert static.content.rstrip(b"\r\n") == b"saved plan static resource"
        assert (await client.get("/assets/missing.txt")).status_code == 404
        results["static"] = {"status": static.status_code, "body": static.text.strip(), "missing": 404}

        health = await client.get("/diagnostics/healthz")
        assert health.status_code == 200 and health.json()["ok"], health.text
        kernel = await client.get("/diagnostics/kernelz")
        assert kernel.status_code == 200 and "ReplayRecord" in kernel.text, kernel.text
        results["diagnostics"] = {"health": health.status_code, "kernel": kernel.status_code}

        path = "/replayrecord"
        denied = await client.post(path, json={"id": 1, "name": "denied"})
        assert denied.status_code == 403 and bootstrap.events == ["security"], (denied.text, bootstrap.events)
        results["denied"] = {"status": denied.status_code, "events": bootstrap.events.copy()}
        bootstrap.events.clear()

        headers = {"x-probe-access": "allow"}
        rejected = await client.post(path, json={"id": 1, "name": "rollback"}, headers=headers)
        assert rejected.status_code == 409, rejected.text
        assert bootstrap.events == ["security", "dependency", "before", "pre_commit"], bootstrap.events
        missing = await client.get(f"{path}/1")
        assert missing.status_code == 404, missing.text
        results["rollback"] = {
            "status": rejected.status_code, "row_lookup": missing.status_code, "events": bootstrap.events.copy(),
        }
        bootstrap.events.clear()

        accepted = await client.post(path, json={"id": 1, "name": "stored"}, headers=headers)
        assert accepted.status_code == 201 and accepted.json()["name"] == "stored", accepted.text
        assert bootstrap.events == ["security", "dependency", "before", "pre_commit", "committed"], bootstrap.events
        assert (await client.get(f"{path}/1")).json()["name"] == "stored"
        results["accepted"] = {"status": accepted.status_code, "events": bootstrap.events.copy()}

    socket = await exchange(
        app, dict(type="websocket", scheme="ws", path="/socket", query_string=b"", headers=[],
                  subprotocols=["jsonrpc"]),
        [
            {"type": "websocket.connect"},
            {"type": "websocket.receive", "text": json.dumps({
                "jsonrpc": "2.0", "method": "SocketRecord.create", "params": {"id": 10, "name": "over ws"}, "id": 1,
            })},
        ],
        {"type": "websocket.disconnect", "code": 1000},
    )
    assert socket[0] == {"type": "websocket.accept", "subprotocol": "jsonrpc"}, socket
    response = json.loads(socket[1]["text"])
    assert response == {"jsonrpc": "2.0", "id": 1, "result": {"id": 10, "name": "over ws"}}, socket
    results["websocket_inner_jsonrpc"] = response

    plan = app.runtime.kernel.kernel_plan(app)
    candidates = plan.proto_indices["webtransport"]["routes"]["/transport"]
    assert sorted((row["lane"], row["rpc_method"]) for row in candidates) == [
        ("bidi_stream", "Control.echo"), ("datagram", None),
    ], candidates

    session = {"session_id": "probe"}
    webtransport = await exchange(
        app, dict(type="webtransport", path="/transport", headers=[], state={}, query_string=b"",
                  quic={"alpn": "h3"}, ext={
                      "transport": {"binding": "webtransport", "alpn": "h3", "secure": True},
                      "webtransport": {"supports_bidi_streams": True, "supports_datagrams": True},
                  }),
        [
            {"type": "webtransport.connect", **session},
            *(
                {"type": "webtransport.stream.receive", **session, "stream_id": str(stream),
                 "stream_direction": "bidi", "data": encode_jsonrpc_record({
                     "jsonrpc": "2.0", "method": "Control.echo", "id": stream,
                 }), "more": False}
                for stream in (4, 8)
            ),
            {"type": "webtransport.datagram.receive", **session, "datagram_id": "datagram-1",
             "data": b"datagram"},
        ],
        {"type": "webtransport.disconnect", **session, "code": 0},
    )
    assert [message["type"] for message in webtransport] == [
        "webtransport.accept", "webtransport.stream.send", "webtransport.stream.send",
        "webtransport.datagram.send", "webtransport.close",
    ], webtransport
    replies = {
        event["stream_id"]: WebTransportRecordDecoder().feed(event["data"], final=True)
        for event in webtransport[1:3]
    }
    assert replies == {
        str(stream): [{"jsonrpc": "2.0", "result": "control reply", "id": stream}]
        for stream in (4, 8)
    }
    assert webtransport[3]["datagram_id"] == "datagram-1"
    assert webtransport[3]["data"] == b"echo:datagram"
    results["webtransport"] = {
        "candidate_count": len(candidates), "stream_replies": replies, "datagram": "echo:datagram",
    }

    trace = bootstrap.timeline.data()["events"]
    kinds = {event["kind"] for event in trace}
    assert {"Invocation", "Atom"} <= kinds, kinds
    results["trace_kinds"] = sorted(kinds)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("artifact", nargs="?", type=Path)
    args = parser.parse_args()
    if args.artifact is None:
        from replay_surface_fixture import app

        print(json.dumps(asyncio.run(probe(app)), sort_keys=True))
    else:
        with load_replay(args.artifact) as (app, proof):
            results = asyncio.run(probe(app))
            assert not proof["compiler_calls"], proof
            print(json.dumps(results, sort_keys=True))
