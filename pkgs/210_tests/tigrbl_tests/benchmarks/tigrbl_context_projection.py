"""Warm ASGI context costs. Run as a script with the local Tigrbl packages.

Each row reports the median of seven unprofiled batch means in microseconds.
Calls include handler, receive and send. Profiling excludes request setup and
response verification. The dynamic-key row exercises compatibility dispatch.
"""

import asyncio
import cProfile
import json
import statistics
import time

from tigrbl import Depends, Request, TigrblApp

PROFILE_REQUESTS = 200


async def plain():
    return {"ok": True}


async def unused(ctx):
    return {"ok": True}


async def operation(ctx):
    return {"ok": ctx.op == "operation"}


async def path(ctx):
    return {"ok": ctx.path == "/path"}


async def request(ctx):
    return {"ok": ctx.request.path == "/request"}


async def literal(ctx):
    return {"ok": ctx.get("op") == "literal"}


async def dynamic(ctx):
    key = "op"
    return {"ok": ctx.get(key) == "dynamic"}


async def post(request: Request):
    return await request.json()


def dep():
    return True


async def dependency(ctx, v=Depends(dep)):
    return {"ok": ctx.method == "GET" and v}


async def template(ctx):
    return {"ok": ctx.path_params["key"] == "a"}


cases = (
    plain,
    unused,
    operation,
    path,
    request,
    literal,
    dynamic,
    post,
    dependency,
    template,
)


async def main():
    app = TigrblApp()
    for fn in cases:
        app.add_route(
            "/" + fn.__name__ + ("/{key}" if fn is template else ""),
            fn,
            methods=["POST" if fn is post else "GET"],
        )
    rows = []
    for fn in cases:
        path_name = "/" + fn.__name__ + ("/a" if fn is template else "")
        headers = [
            (b"host", b"localhost"),
            (b"accept", b"*/*"),
            (b"accept-encoding", b"identity"),
            (b"user-agent", b"aiohttp"),
        ]
        if fn is post:
            headers.extend(
                [(b"content-type", b"application/json"), (b"content-length", b"11")]
            )

        async def receive():
            return {"type": "http.request", "body": b'{"ok":true}', "more_body": False}

        async def send(msg):
            out.append(msg)

        async def batch(n, pr=None):
            nonlocal out
            elapsed = 0
            for _ in range(n):
                out = []
                scope = dict(
                    type="http",
                    method="POST" if fn is post else "GET",
                    path=path_name,
                    headers=headers.copy(),
                    query_string=b"",
                    state={},
                )
                if pr is None:
                    t = time.perf_counter_ns()
                    await app(scope, receive, send)
                    elapsed += time.perf_counter_ns() - t
                else:
                    pr.enable()
                    try:
                        await app(scope, receive, send)
                    finally:
                        pr.disable()
                assert out[0]["status"] == 200 and json.loads(out[-1]["body"]) == {
                    "ok": True
                }, (path_name, out)
            return elapsed / n / 1000

        out = []
        await batch(150)
        samples = [await batch(500) for _ in range(7)]
        pr = cProfile.Profile()
        await batch(PROFILE_REQUESTS, pr)
        stats = pr.getstats()
        total = (
            sum(
                x.callcount
                for x in stats
                if not isinstance(x.code, str) or "_lsprof.Profiler" not in x.code
            )
            / PROFILE_REQUESTS
        )
        row = dict(
            case=fn.__name__,
            us=round(statistics.median(samples), 2),
            calls=round(total),
            hot=sum(
                x.callcount
                for x in stats
                if getattr(x.code, "co_name", "") == "get"
                and "hot_namespaces" in x.code.co_filename
            )
            / PROFILE_REQUESTS,
        )
        rows.append(row)
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
