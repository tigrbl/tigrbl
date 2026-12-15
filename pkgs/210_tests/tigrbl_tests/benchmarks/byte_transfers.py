"""Compare buffered bytes and incremental responses on ASGI and live HTTP/1.1."""

import asyncio
import json
import logging
import random
import statistics
import sys
import time
from pathlib import Path

import httpx
import invocation_frames as b
from tigrbl import Request, Response, StreamingResponse, TigrblApp
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer

app = TigrblApp()
media = "application/octet-stream"
seen = None


@app.post("/upload")
async def upload(request: Request):
    global seen
    seen = request.body
    return Response(content=b"ok", media_type=media)


@app.get("/download")
async def download():
    return Response(content=payload, media_type=media)


@app.get("/stream")
async def stream():
    async def parts():
        for piece in chunks:
            yield piece

    return StreamingResponse(parts(), media_type=media)


async def run():
    global payload, chunks, seen
    server = TigrCornServer(
        app,
        build_config(host="127.0.0.1", port=0, lifespan="off", http_versions=["1.1"]),
    )
    await server.start()
    logging.disable(logging.INFO)
    port = server._listeners[0].server.sockets[0].getsockname()[1]
    results = []
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            headers={"accept-encoding": "identity"},
        ) as client:
            for size in [1024, 1048576]:
                payload = random.Random(size).randbytes(size)
                chunks = [payload[i : i + 65536] for i in range(0, size, 65536)]
                for mode in ["asgi", "loopback"]:
                    for path in ["/upload", "/download", "/stream"]:
                        post = path == "/upload"
                        method = "POST" if post else "GET"
                        expected = b"ok" if post else payload
                        headers = (
                            {"content-type": media, "content-length": str(size)}
                            if post
                            else {}
                        )
                        samples = []
                        for i in range(-5, 50 if size <= 65536 else 15):
                            seen = None
                            sent = []
                            incoming = iter(enumerate(chunks if post else [b""]))

                            async def receive():
                                n, data = next(incoming)
                                return dict(
                                    type="http.request",
                                    body=data,
                                    more_body=post and n + 1 < len(chunks),
                                )

                            async def send(msg):
                                sent.append(msg)

                            scope = dict(
                                type="http",
                                path=path,
                                scheme="http",
                                method=method,
                                http_version="1.1",
                                headers=[
                                    (k.encode(), v.encode()) for k, v in headers.items()
                                ],
                                query_string=b"",
                                state={},
                            )
                            start = time.perf_counter_ns()
                            if mode == "asgi":
                                await app(scope, receive, send)
                            else:
                                response = await client.request(
                                    method,
                                    path,
                                    content=payload if post else None,
                                    headers=headers,
                                )
                            elapsed = (time.perf_counter_ns() - start) / 1000
                            if mode == "asgi":
                                assert sent[0]["status"] == 200 and not sent[-1].get(
                                    "more_body"
                                ), str(sent[0])[:200]
                                assert b"".join(b.bodies(sent)) == expected
                            else:
                                assert (
                                    response.status_code == 200
                                    and response.content == expected
                                ), (response.status_code, response.content[:80])
                            if post:
                                assert seen == payload
                            if i >= 0:
                                samples.append(elapsed)
                        row = dict(
                            path=path,
                            mode=mode,
                            size=size,
                            median=statistics.median(samples),
                            p95=statistics.quantiles(
                                samples, n=100, method="inclusive"
                            )[94],
                            below100=sum(v < 100 for v in samples),
                            samples=samples,
                        )
                        print(
                            mode,
                            path,
                            size,
                            round(row["median"], 1),
                            round(row["p95"], 1),
                            row["below100"],
                            flush=True,
                        )
                        results.append(row)
                        Path(sys.argv[1]).write_text(json.dumps(results))
    finally:
        await server.close()


if __name__ == "__main__":
    asyncio.run(run())
