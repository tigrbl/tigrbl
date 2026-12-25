# Incremental byte operations

Declare ops.upload and ops.download in the operations sequence of a TigrblApp or TigrblRouter. Tables use the same factories in __tigrbl_ops__. Each transfer runs one operation. Consume the upload through EOF before returning a receipt. Yield bytes from an async generator for downloads. The example counts input and generates sample output without retaining either body.

```python
from tigrbl import TigrblApp, TigrblRouter, TransferSpec, ops

carriers = ("http", "ws", "webtransport")
limits = TransferSpec(chunk_size=65536, max_buffer_bytes=262144,
                      max_transfer_bytes=256 * 1024 * 1024)

async def ingest(ctx):
    total = 0
    async for chunk in ctx.stream:
        total += len(chunk)
    return {"size": total}

async def export(ctx):
    for _ in range(16):
        yield bytes(65536)

app = TigrblApp(ops=(
    ops.upload(path="/ingest", handler=ingest, carriers=carriers, transfer=limits),
))
router = TigrblRouter(ops=(
    ops.download(path="/export", handler=export, transfer=limits),
))
app.include_router(router)
```

HTTP is the default. Upload uses POST and download uses GET. Set method to override. HTTP can share a path across methods. Use distinct paths for persistent operations and unique operation aliases when declaring multiple uploads or downloads. Register persistent carriers on the app or router. The compiler installs a separate binding per carrier. Each transfer uses the existing operation chain. There is no per-chunk route lookup. The default transfer policy has no total size cap. Set explicit limits for untrusted inputs and configure the server's own request limits.

## Table member content

With a configured S3 client and the S3 engine package installed, register the provider and define the object engine before declaring the table.

```python
from tigrbl import EngineSpec, ops
from tigrbl_engine_s3 import register

register()
objects = EngineSpec(kind="s3", mapping={"client": client, "bucket": bucket})

# Inside the table class
__tigrbl_ops__ = (
    ops.upload(engine=objects),
    ops.download(engine=objects),
)
```

This adds HTTP POST and GET at the member content path, for example `/asset/{item_id}/content`. The table can keep a relational engine for CRUD. Authorize access to the member and object key in application policy.

## Choosing an engine

Every canonical factory accepts either `engine=` or `engine_name=`. Use a registered name to share an inventory entry. The same selection works on apps, routers and tables.

```python
from tigrbl import TigrblApp, ops
from tigrbl_core._spec import TransferSpec

# With "objects" registered in the engine inventory
small = TransferSpec(mode="buffered", max_buffer_bytes=1024 * 1024)
app = TigrblApp(ops=(
    ops.upload(path="/files/{key}", engine_name="objects", transfer=small),
    ops.download(path="/files/{key}", engine_name="objects"),
))
```

An explicit selector takes precedence over `@engine_ctx(objects)` on a handler. The decorator selects the same provider when the declaration has no explicit selector. Supplying a handler keeps application code responsible for moving bytes. Omit the handler to use the engine capability directly. Bare `ops.upload()` and `ops.download()` keep the legacy operation behavior.

The adapter binds one capability at mount time. Buffered operations select `blob.write` or `blob.read` and enforce the smaller of the buffer and total transfer limits. Generic buffered readers can allocate the full object before validation. The S3 reader limits its SDK read. Incremental operations select `blob.write_stream` or `blob.read_stream`. S3 also holds a multipart part buffer.

The operation chain acquires one session per transfer, including each WS lane and WT stream. Uploads use a write transaction. S3 stages parts, publishes at commit and aborts pending multipart uploads on rollback or close. A receipt follows commit. Downloads use a read transaction. Buffered reads materialize in the handler. For incremental HTTP the handler creates a reader before commit and the session stays open through delivery. The reader must support consumption after commit. WS and WT consume the reader inside the handler. An S3 commit cannot make a separate SQL update atomic or recall bytes already sent.

## Persistent peers

WebSocket clients negotiate tigrbl.bytes.v1. Each binary message starts with a four-byte big-endian lane ID and a one-byte type. OPEN (0), DATA (1), FIN (2), CANCEL (3), CREDIT (4) and ERROR (5) apply to that lane. Wait for credit before sending DATA. CREDIT carries one byte counting additional chunks. Use at most 16 simultaneous lanes. For downloads send OPEN followed by FIN. Uploads return an optional JSON receipt in DATA before FIN. Outbound delivery awaits the socket writer.

WebTransport uses one client-initiated bidirectional stream per operation. Send raw bytes and FIN for uploads, or just FIN for downloads. Read the receipt or content on the reverse side. No per-chunk record prefixes are used for these operations. Slow or over-budget lanes may terminate. Do not treat a truncated response as a successful upload.

## Deployment and verification

The HTTP adapter uses standard ASGI body events. Progressive delivery also requires the server and any proxy to avoid collecting the full body. Tigrcorn PR 80 enables progressive multi-message delivery. Provide required headers before sending bytes. For computed entity metadata, use an HTTP-only download with transfer=TransferSpec(mode="buffered"). Tigrbl checks for "tigr.http.response.buffer" in scope extensions once before opening the producer. If unavailable it returns HTTP 501. Otherwise it requests collection on http.response.start and continues yielding bounded chunks to the server. Server limits and spooling govern whole-response storage. This option applies to HTTP download handlers. Engine-backed buffered reads return ordinary HTTP responses without this extension. Declared trailer responses still use collection.

See [measurements](../pkgs/210_tests/tigrbl_tests/benchmarks/TRANSFER_RESULTS.md) for workload definitions and limitations.
