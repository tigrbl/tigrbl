"""Real loopback servers. Run with TIGRBL_CONFORMANCE=1 and the peer wheels installed."""

import asyncio
import datetime as dt
import ipaddress
import json
import os
import runpy
import ssl
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

if os.getenv("TIGRBL_CONFORMANCE") != "1":
    pytest.skip("explicit cross-repository network run", allow_module_level=True)

import httpx
import websockets
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from tigrcorn import EmbeddedServer
from tigrcorn.config.load import build_config
from tigrbl import TigrblApp, WebTransportBindingSpec
from tigrbl_core._spec import TextFramingSpec

HOST = "127.0.0.1"
DEMO = (
    Path(__file__).resolve().parents[4] / "170_examples/websocket_realtime_ops/app.py"
)


@pytest.fixture
def demo(monkeypatch):
    # The parent fixture resets SQLAlchemy metadata after every case. Resolve
    # the demo's unqualified models:Message against a fresh module each time.
    monkeypatch.syspath_prepend(str(DEMO.parent))
    monkeypatch.delitem(sys.modules, "models", raising=False)
    try:
        yield runpy.run_path(str(DEMO))
    finally:
        sys.modules.pop("models", None)


@pytest.fixture
def identity(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem, private = tmp_path / "cert.pem", tmp_path / "key.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(pem), str(private), list(cert.fingerprint(hashes.SHA256()))


@asynccontextmanager
async def serve(app, identity=None, udp=False, origin=None):
    options = {}
    if identity:
        options.update(ssl_certfile=identity[0], ssl_keyfile=identity[1])
    if udp:
        options.update(
            transport="udp",
            http_versions=["3"],
            protocols=["webtransport"] if origin else ["http3"],
        )
        if origin:
            options.update(
                webtransport_path="/wt",
                webtransport_origins=[origin],
                webtransport_profiles=["chromium"],
                webtransport_preferred_profile="chromium",
            )
    else:
        options.update(
            http_versions=["1.1", "2"] if identity else ["1.1"], websocket=True
        )
    config = build_config(host=HOST, port=0, lifespan="off", **options)
    async with EmbeddedServer(app, config) as server:
        yield f"{HOST}:{server.bound_endpoints()[0][1]}"


def health_app():
    app = TigrblApp()

    async def health():
        return {"ok": True}

    app.add_route("/health", health, methods=("GET",))
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize("tls", [False, True])
async def test_http(identity, tls):
    async with serve(health_app(), identity if tls else None) as addr:
        async with httpx.AsyncClient(
            http1=not tls,
            http2=tls,
            verify=ssl.create_default_context(cafile=identity[0]),
            trust_env=False,
        ) as client:
            res = await client.get(
                ("https://" if tls else "http://") + addr + "/health"
            )
            assert res.http_version == ("HTTP/2" if tls else "HTTP/1.1")
            assert res.status_code == 200
            assert res.json() == {"ok": True}


def rpc(i):
    return {
        "jsonrpc": "2.0",
        "method": "Message.create",
        "params": {"id": f"msg-{i}", "thread_id": "thread:alpha", "body": "hello"},
        "id": i,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("tls", [False, True])
async def test_rpc(identity, tls, demo):
    async with serve(demo["build_app"](), identity if tls else None) as addr:
        url = ("wss://" if tls else "ws://") + addr + demo["WEBSOCKET_PATH"]
        options = {"proxy": None, "open_timeout": 4, "close_timeout": 2}
        if tls:
            options["ssl"] = ssl.create_default_context(cafile=identity[0])
            options["ssl"].set_alpn_protocols(["http/1.1"])

        async def request(i):
            async with websockets.connect(
                url, subprotocols=["jsonrpc"], **options
            ) as ws:
                assert ws.subprotocol == "jsonrpc"
                await ws.send(json.dumps(rpc(i)))
                response = json.loads(await asyncio.wait_for(ws.recv(), 4))
                assert response["id"] == i
                assert response["result"]["id"] == f"msg-{i}"
                assert response["result"]["published"] is False

        await asyncio.gather(*(request(i) for i in range(8)))
        with pytest.raises(websockets.exceptions.InvalidStatus) as exc:
            async with websockets.connect(url, subprotocols=["unknown"], **options):
                pytest.fail("unexpected acceptance")
        assert exc.value.response.status_code == 403
        await request(9)


@pytest.mark.asyncio
async def test_http3(identity):
    from aioquic.asyncio import QuicConnectionProtocol, connect
    from aioquic.h3.connection import H3Connection
    from aioquic.h3.events import DataReceived, HeadersReceived
    from aioquic.quic.configuration import QuicConfiguration

    class Client(QuicConnectionProtocol):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            self.http = H3Connection(self._quic)
            self.events = asyncio.Queue()

        def quic_event_received(self, event):
            for item in self.http.handle_event(event):
                self.events.put_nowait(item)

    async def fetch(addr):
        config = QuicConfiguration(
            is_client=True, alpn_protocols=["h3"], cafile=identity[0]
        )
        async with connect(
            HOST, int(addr.split(":")[1]), configuration=config, create_protocol=Client
        ) as client:
            sid = client._quic.get_next_available_stream_id()
            client.http.send_headers(
                sid,
                [
                    (b":method", b"GET"),
                    (b":scheme", b"https"),
                    (b":authority", addr.encode()),
                    (b":path", b"/health"),
                ],
                end_stream=True,
            )
            client.transmit()
            data = bytearray()
            status = None
            while True:
                item = await client.events.get()
                if (
                    not isinstance(item, (DataReceived, HeadersReceived))
                    or item.stream_id != sid
                ):
                    continue
                if isinstance(item, HeadersReceived):
                    status = dict(item.headers)[b":status"]
                else:
                    data.extend(item.data)
                if item.stream_ended:
                    break
            assert status == b"200"
            assert json.loads(data) == {"ok": True}

    async with serve(health_app(), identity, udp=True) as addr:
        await asyncio.wait_for(fetch(addr), 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["ws", "wt", "datagram"])
async def test_browser(identity, transport, demo):
    from playwright.async_api import async_playwright

    async with async_playwright() as automation, serve(health_app()) as source:
        origin = "http://" + source
        browser = await automation.chromium.launch(
            channel=os.getenv("CHROME_CHANNEL", "chrome"), headless=True
        )
        try:
            page = await browser.new_page()
            await page.goto(origin + "/health")
            if transport == "ws":
                async with serve(demo["build_app"]()) as addr:
                    result = await asyncio.wait_for(
                        page.evaluate(
                            """([url,payload])=>new Promise((resolve,reject)=>{
                        const ws=new WebSocket(url,"jsonrpc");
                        ws.onopen=()=>ws.send(JSON.stringify(payload));
                        ws.onmessage=e=>{resolve([ws.protocol,JSON.parse(e.data)]);ws.close()};
                        ws.onerror=()=>reject(Error("websocket failed"));
                    })""",
                            ["ws://" + addr + demo["WEBSOCKET_PATH"], rpc(42)],
                        ),
                        8,
                    )
                    assert result[0] == "jsonrpc"
                    assert result[1]["id"] == 42
                    assert result[1]["result"]["id"] == "msg-42"
            else:
                app = TigrblApp()
                from tigrbl_core._spec.hook_spec import HookSpec
                from tigrbl_core._spec.hook_types import HookPhase

                seen = []

                def capture(ctx):
                    seen.append("before")

                def done(ctx):
                    seen.append("after")

                app.hooks = (
                    HookSpec(
                        phase=HookPhase.PRE_HANDLER,
                        fn=capture,
                        family=("stream",),
                        subevents=("stream.chunk.received",),
                        name="before",
                    ),
                    HookSpec(
                        phase=HookPhase.POST_HANDLER,
                        fn=done,
                        family=("stream",),
                        subevents=("stream.chunk.emit",),
                        name="after",
                    ),
                )

                async def echo(ctx):
                    seen.append(ctx.get("body"))
                    return "pong"

                app.add_route(
                    "/wt",
                    echo,
                    methods=("POST",),
                    tigrbl_binding=WebTransportBindingSpec(
                        proto="webtransport",
                        path="/wt",
                        profile="datagram"
                        if transport == "datagram"
                        else "bidi_stream",
                        inner_framing=TextFramingSpec(),
                    ),
                    tigrbl_exchange="bidirectional_stream",
                )
                async with serve(app, identity, udp=True, origin=origin) as addr:
                    result = await asyncio.wait_for(
                        page.evaluate(
                            """async ([url,hash,lane])=>{
                        const wt=new WebTransport(url,{serverCertificateHashes:[{algorithm:'sha-256',value:new Uint8Array(hash)}]});
                        await wt.ready;
                        try {
                            if(lane==="datagram"){
                                const reader=wt.datagrams.readable.getReader();
                                const writer=wt.datagrams.writable.getWriter();
                                await writer.write(new TextEncoder().encode("ping"));
                                return new TextDecoder().decode((await reader.read()).value);
                            }
                            const stream=await wt.createBidirectionalStream();
                            const writer=stream.writable.getWriter();
                            await writer.write(new TextEncoder().encode("pi"));
                            await writer.write(new TextEncoder().encode("ng"));
                            await writer.close();
                            const reader=stream.readable.getReader();
                            let result="";
                            while(result.length<4){
                                const {done,value}=await reader.read();
                                if(done) break;
                                result+=new TextDecoder().decode(value);
                            }
                            return result;
                        } finally {wt.close()}
                    }""",
                            ["https://" + addr + "/wt", identity[2], transport],
                        ),
                        12,
                    )
                    assert result == "pong"
                    assert seen == (
                        ["before", b"ping", "after"] if transport == "wt" else [b"ping"]
                    )
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_http_form():
    from tigrbl_concrete._concrete._request import Request

    app = TigrblApp()

    async def upload(request: Request):
        form = await request.form()
        file = request.files["avatar"]
        if isinstance(file, list):
            file = file[0]
        return [form["name"], file.filename, file.text()]

    app.add_route("/upload", upload, methods=("POST",))
    async with serve(app) as addr, httpx.AsyncClient(trust_env=False) as client:
        result = await client.post(
            "http://" + addr + "/upload",
            data={"name": "alice"},
            files={"avatar": ("image.txt", b"hello", "text/plain")},
        )
        assert result.status_code == 200
        assert result.json() == ["alice", "image.txt", "hello"]


@pytest.mark.asyncio
async def test_http_rpc(demo):
    app = demo["build_app"]()
    app.mount_jsonrpc()
    async with serve(app) as addr, httpx.AsyncClient(trust_env=False) as client:
        response = await client.post("http://" + addr + "/rpc", json=rpc(17))
        assert response.status_code == 200
        body = response.json()
        assert "error" not in body, body
        assert body["id"] == 17
        assert body["result"]["id"] == "msg-17"
