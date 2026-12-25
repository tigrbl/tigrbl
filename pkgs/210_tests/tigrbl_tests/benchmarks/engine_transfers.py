"""ASGI transfer benchmark with the S3 session and an in-process SDK double."""

import asyncio
import inspect
import statistics
import sys
from io import BytesIO
from time import perf_counter_ns

from tigrbl import EngineSpec, TigrblApp, ops
from tigrbl_core._spec import TransferSpec
from tigrbl_engine_s3 import register


class Client:
    def put_object(self, Body, **kwargs):
        self.data = Body

    def get_object(self, **kwargs):
        return {"Body": BytesIO(self.data)}

    def unexpected(self, **kwargs):
        raise AssertionError("unexpected multipart request")

    create_multipart_upload = upload_part = complete_multipart_upload = (
        abort_multipart_upload
    ) = unexpected


async def main(observer=None):
    register()
    client = Client()
    spec = EngineSpec(kind="s3", mapping={"client": client, "bucket": "bench"})
    legacy = "engine" not in inspect.signature(ops.upload).parameters
    selector = {"storage" if legacy else "engine": spec}
    part = b"x" * 65536
    payload = part * 16
    for mode in ("incremental", "buffered"):
        if legacy and mode == "buffered":
            continue
        policy = TransferSpec(mode=mode, max_buffer_bytes=len(payload))
        app = TigrblApp(
            ops=tuple(
                factory(path="/file/{key}", transfer=policy, **selector)
                for factory in (ops.upload, ops.download)
            )
        )
        for method in ("POST", "GET"):

            async def run():
                left = 16 if method == "POST" else 0
                sent = 0

                async def receive():
                    nonlocal left
                    left -= 1
                    return dict(
                        type="http.request",
                        body=part if left >= 0 else b"",
                        more_body=left > 0,
                    )

                async def send(event):
                    nonlocal sent
                    assert event.get("status", 200) == 200
                    sent += len(event.get("body", b""))

                await app(
                    dict(
                        type="http",
                        method=method,
                        scheme="http",
                        http_version="1.1",
                        path="/file/x",
                        headers=[],
                        query_string=b"",
                        state={},
                    ),
                    receive,
                    send,
                )
                assert sent == len(payload) if method == "GET" else sent > 0

            if observer is not None:
                await observer(("ASGI", "Tigrbl", "S3-double", mode, method), run, 100)
                assert client.data == payload
                continue

            if "--worker" in sys.argv:
                import json

                for line in sys.stdin:
                    if line.strip() == "next":
                        break
                    times = []
                    for _ in range(int(line)):
                        start = perf_counter_ns()
                        await run()
                        times.append((perf_counter_ns() - start) / 1000)
                        assert client.data == payload
                    print(json.dumps(times), flush=True)
                continue

            samples = []
            for i in range(110):
                start = perf_counter_ns()
                await run()
                if i >= 10:
                    samples.append((perf_counter_ns() - start) / 1000)
                assert client.data == payload
            calls = 0

            def profile(frame, event, arg):
                nonlocal calls
                if event == "call":
                    calls += 1

            sys.setprofile(profile)
            try:
                await run()
            finally:
                sys.setprofile(None)
            print(mode, method, round(statistics.median(samples), 1), calls)


if __name__ == "__main__":
    asyncio.run(main())
