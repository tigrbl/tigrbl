# Package Layers

The root [`index.toml`](../../index.toml) is the machine-readable package layer index. This document is
the human-readable projection for repository maintainers.

The index is dependency-oriented and the package directories physically follow
the layer ids under `pkgs/<layer-id>/<package>`. Published distribution names and
Python import roots remain stable; the numbered folders encode ownership and
dependency order.

## Dependency Rule

Packages may depend on packages in a lower-numbered layer or the same layer.
Higher-layer dependencies require a reason in the source package's
`metadata.tigrbl.legacy_dependency_exceptions`. Repository tests check these
entries against the runtime declarations in `pyproject.toml`. The shared
schema validates the acyclic dependency graph recorded in `dependencies`.

See [Stateful record streams](STREAM_PIPELINES.md) for the stream factory lifecycle and package wiring.

## Layers

| Layer | Title | Packages |
|---:|---|---|
| 00 | Typing | `tigrbl_typing` |
| 01 | Spec | `tigrbl_spec` |
| 02 | Model | `tigrbl_model` |
| 10 | Core | `tigrbl_core`, `tigrbl_migrations` |
| 11 | Codecs | `tigrbl_codecs`, `tigrbl_codec_bytes`, `tigrbl_codec_cbor`, `tigrbl_codec_fixed`, `tigrbl_codec_json`, `tigrbl_codec_orjson`, `tigrbl_codec_msgpack`, `tigrbl_codec_protobuf`, `tigrbl_codec_text` |
| 12 | Record framing | `tigrbl_framing_header`, `tigrbl_framing_base`, `tigrbl_framing_datagram`, `tigrbl_framing_delimiter`, `tigrbl_framing_fixed_size`, `tigrbl_framing_length_prefixed`, `tigrbl_framing_stream`, `tigrbl_framing_varint_length`, `tigrbl_framing_whole_message` |
| 13 | Application framing | `tigrbl_framing_app_frame`, `tigrbl_framing_jsonrpc`, `tigrbl_framing_multipart`, `tigrbl_framing_sse` |
| 14 | Framing composition | `tigrbl_framing`, `tigrbl_framing_ndjson` |
| 15 | Protocols | `tigrbl_protocols` |
| 16 | Containers | `tigrbl_containers` |
| 17 | Buffering | `tigrbl_buffering` |
| 20 | Base | `tigrbl_base` |
| 30 | ORM | `tigrbl_orm` |
| 40 | Atoms | `tigrbl_atoms` |
| 45 | Kernel | `tigrbl_kernel` |
| 50 | Runtime | `tigrbl_runtime` |
| 60 | Operations | `tigrbl_ops_ltap`, `tigrbl_ops_olap`, `tigrbl_ops_oltp`, `tigrbl_ops_realtime`, `tigrbl_ops_webtransport` |
| 70 | Concrete | `tigrbl_concrete` |
| 80 | Facade | `tigrbl` |
| 90 | Engines | `tigrbl_engine_bigquery`, `tigrbl_engine_clickhouse`, `tigrbl_engine_csv`, `tigrbl_engine_dataframe`, `tigrbl_engine_duckdb`, `tigrbl_engine_iceberg`, `tigrbl_engine_inmemcache`, `tigrbl_engine_inmemory`, `tigrbl_engine_membloom`, `tigrbl_engine_memdedupe`, `tigrbl_engine_memkv`, `tigrbl_engine_memlru`, `tigrbl_engine_mempubsub`, `tigrbl_engine_memqueue`, `tigrbl_engine_memrate`, `tigrbl_engine_mariadb`, `tigrbl_engine_numpy`, `tigrbl_engine_pandas`, `tigrbl_engine_pgsqli_wal`, `tigrbl_engine_postgres`, `tigrbl_engine_pyspark`, `tigrbl_engine_redis`, `tigrbl_engine_rediscachethrough`, `tigrbl_engine_rom`, `tigrbl_engine_s3`, `tigrbl_engine_s3fs`, `tigrbl_engine_snowflake`, `tigrbl_engine_sqlite`, `tigrbl_engine_xlsx` |
| 95 | Client | `tigrbl_client` |
| 96 | Examples | `equivalence_contracts`, `tigrbl_examples`, `transport_surface_matrix_demo`, `websocket_realtime_ops` |
| 97 | Test Suite | `tigrbl_tests` |
| 98 | Experimental | `tigrbl_mcp` |
| 99 | Deprecated | `tigrbl_canon` |

## Current Exceptions

The layer index intentionally records current dependency inversions instead of
hiding them. New inversions should not be added casually; either move the
dependency to a lower layer, move the package to the correct layer, or add a
short-lived exception with an owner-facing reason.

Current exceptions:

- `tigrbl -> tigrbl_canon`
- `tigrbl_base -> tigrbl_atoms`
- `tigrbl_atoms -> tigrbl_ops_olap`
- `tigrbl_atoms -> tigrbl_ops_oltp`
- `tigrbl_atoms -> tigrbl_ops_realtime`
- `tigrbl_atoms -> tigrbl_ops_webtransport`

## Maintenance

When adding, removing, or moving a package:

1. Update `index.toml`.
2. Update this document and `docs/developer/PACKAGE_CATALOG.md`.
3. Run `uv run pytest pkgs/210_tests/tigrbl_tests/tests/unit/test_package_layers.py -q`.
