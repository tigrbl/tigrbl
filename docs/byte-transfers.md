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

With a configured S3 client and the S3 engine package installed, register the provider and define storage before declaring the table.

```python
from tigrbl import EngineSpec, ops
from tigrbl_engine_s3 import register

register()
storage = EngineSpec(kind="s3", mapping={"client": client, "bucket": bucket})

# Inside the table class
__tigrbl_ops__ = (
    ops.upload(storage=storage),
    ops.download(storage=storage),
)
```

This adds HTTP POST and GET on the member content path, for example /asset/{item_id}/content. Use handler= instead of storage= for application-managed bytes. Existing operations declared without either keep their buffered behavior. The table engine can remain a database. The storage binding requires the corresponding provider capability and a separate session. Authorize the member and storage key in application policy. Streaming does not make external storage and a database transaction atomic. Stage content before committing references and clean up unreferenced objects if persistence fails. S3 multipart uploads also allocate a part buffer independently of the transport budget.

## Persistent peers

WebSocket clients negotiate tigrbl.bytes.v1. Each binary message starts with a four-byte big-endian lane ID and a one-byte type. OPEN (0), DATA (1), FIN (2), CANCEL (3), CREDIT (4) and ERROR (5) apply to that lane. Wait for credit before sending DATA. CREDIT carries one byte counting additional chunks. Use at most 16 simultaneous lanes. For downloads send OPEN followed by FIN. Uploads return an optional JSON receipt in DATA before FIN. Outbound delivery awaits the socket writer.

WebTransport uses one client-initiated bidirectional stream per operation. Send raw bytes and FIN for uploads, or just FIN for downloads. Read the receipt or content on the reverse side. No per-chunk record prefixes are used for these operations. Slow or over-budget lanes may terminate. Do not treat a truncated response as a successful upload.

## Deployment and verification

The HTTP adapter uses standard ASGI body events. Progressive delivery also requires the server and any proxy to avoid collecting the full body. Tigrcorn PR 80 enables progressive multi-message delivery. Provide required headers before sending bytes. For computed entity metadata, use an HTTP-only download with transfer=TransferSpec(mode="buffered"). Tigrbl checks for "tigr.http.response.buffer" in scope extensions once before opening the producer. If unavailable it returns HTTP 501. Otherwise it requests collection on http.response.start and continues yielding bounded chunks to the server. Server limits and spooling govern whole-response storage. This option applies to HTTP download handlers. Table storage operations continue using incremental provider bindings. Declared trailer responses still use collection.

See [measurements](../pkgs/210_tests/tigrbl_tests/benchmarks/TRANSFER_RESULTS.md) for workload definitions and limitations.
