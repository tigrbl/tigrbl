# Incremental transfer measurements

[All workloads and changes relative to the previous stage and original baseline](transfer-comparison.csv). Negative latency changes mean faster. Each row identifies both source revisions.

Windows, CPython 3.13.14. The first baseline was captured before implementation at edbc70eb and ba5f699. It measured 152.22, 82.97 and 92.66 microseconds for HTTP, WS and WT, with a 14.47 ms HTTP/1.1 streamed MiB. The following comparison replays the same source baseline and all stages in clean checkouts with one fixed harness. Use the replay for consistent comparisons. Run scripts with both corresponding revisions on the Python import path.

## Medians in microseconds

| Stage | HTTP | WS | WT | H1 stream 1 MiB | H2 handler | H3 parser |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 122.94 | 103.37 | 117.92 | 15121.2 | 346.95 | 153.55 |
| 1 | 117.75 | 90.94 | 130.48 | 16873.8 | 345.2 | 145.15 |
| 2 | 126.68 | 107.58 | 136.55 | 15562.3 | 222.8 | 150.35 |
| 3 | 133.98 | 96.54 | 101.1 | 12479.0 | 203.95 | 94.8 |
| 4 | 89.82 | 75.8 | 93.94 | 13671.9 | 213.95 | 94.9 |
| 5 | 92.32 | 76.45 | 95.93 | 2225.5 | 205.4 | 95.2 |
| 6 | 88.53 | 82.31 | 92.08 | 2188.0 | 111.1 | 94.65 |
| 7 | 95.88 | 81.06 | 127.02 | 2195.7 | 110.5 | 62.2 |
| 8 | 89.21 | 78.84 | 96.2 | 2387.2 | 115.55 | 59.3 |
| 9 | 97.29 | 80.97 | 97.79 | 2180.2 | 108.4 | 60.4 |
| 9b | 91.51 | 77.62 | 102.89 | 3033.9 | 168.9 | 102.2 |
| 10 | 98.67 | 83.42 | 116.98 | 2220.2 | 109.0 | 61.65 |
| 10b | 94.98 | 75.86 | 94.18 | 3477.6 | 183.95 | 105.7 |
| 10c | 93.21 | 93.12 | 117.22 | 2236.3 | 109.25 | 60.75 |

0 is the original pair. 1 adds harnesses, 2 policy, 3 provider contracts, 4 HTTP binding, 5 H1 delivery, 6 H2 delivery, 7 H3 delivery, 8 persistent carriers, 9 S3 and 9b declared length enforcement. 10 exposes public operations, 10b separates carrier registrations and 10c handles trailers and explicit buffering.

- transfer_controls.py output.json measures command JSON, 11 blocks of 80 invocations. The profile separately counts Python call events in tigrbl_ paths including coroutine resumes. Every replay stage measured 22401 / 18491 / 20569 events. These counts exclude server internals and cannot establish zero overhead. The original standalone WT run differed by two events.
- byte_transfers.py output.json uses the existing buffered upload, whole download and StreamingResponse at 1 KiB and 1 MiB with ASGI and HTTP/1.1 loopback. Client work is included. The clearest improvement is the live multi-message response, which bypasses whole-entity processing. Single-body measurements fluctuate.
- Tigrcorn benchmarks/measure_h2.py uses a capture writer for 32 KiB. Early delivery moved from 0 to 65 of 65 trials. measure_h3.py parses 32 KiB in 1024-byte fragments. The first fragment exposed 1019 payload bytes after stage 7, previously zero.
- Sequential samples on a shared machine fluctuate substantially. Small differences and changes to workloads that do not exercise new features cannot be attributed to the code. In particular these controls do not measure S3 throughput.

## New public API only

incremental_bytes.py output.json uses a synthetic non-retaining ASGI peer, 64 KiB blocks and seven timed trials. First means first application input or outgoing payload. Timings include payload creation, validation and peer synchronization. Peak is a separate tracemalloc run including the peer. No socket, RSS or live storage is measured. Earlier stages lacked this combined API.

| Carrier | Direction | MiB | Median µs | First µs | Peak Python bytes |
|---|---|---:|---:|---:|---:|
| http | upload | 1 | 280.1 | 134.0 | 156504 |
| http | upload | 64 | 3544.2 | 157.5 | 160168 |
| http | download | 1 | 211.9 | 152.3 | 158396 |
| http | download | 64 | 3283.9 | 230.0 | 158244 |
| websocket | upload | 1 | 302.4 | 105.0 | 295261 |
| websocket | upload | 64 | 9721.4 | 153.5 | 299125 |
| websocket | download | 1 | 218.5 | 117.8 | 294779 |
| websocket | download | 64 | 5137.9 | 149.2 | 295035 |
| webtransport | upload | 1 | 522.6 | 225.0 | 249631 |
| webtransport | upload | 64 | 7501.5 | 181.1 | 252775 |
| webtransport | download | 1 | 333.4 | 199.1 | 178400 |
| webtransport | download | 64 | 3466.4 | 182.9 | 178352 |

## Reconciliation with compiled HTTP context

[Four-way comparison](compiled-transfer-comparison.csv) uses a fixed Tigrcorn 3166248 and the same harness across the common Tigrbl base edbc70eb, compiled context c1833178, transfer branch e84d0123 and merge 5b111369. This isolates Tigrbl changes from server changes. Delta columns compare the merge to each named revision. Negative values mean lower latency.

All ten context projection cases matched c1833178 in calls per request. The three command controls also matched c1833178 in profiled Tigrbl events per 80 operations. Compared with e84d0123, the merge removes 320 HTTP events and adds 76 each for WS and WT. The latter differences were already present on c1833178. The two profilers count different scopes. Sequential timing samples vary and do not establish latency parity.

The merged public API passed all twelve synthetic ASGI transfer workloads at 1 and 64 MiB. Fixed and templated HTTP uploads each constructed one reader, while ordinary POST constructed none.

## Optional response buffering

The same control harness compared Tigrbl e8391c26 and Tigrcorn 3166248 to their combined extension changes. Profiled Tigrbl events per 80 commands remained 22081 HTTP, 18567 WS and 20645 WT. Medians in microseconds moved from 95.12 to 130.00 HTTP, 104.53 to 111.75 WS and 121.86 to 101.18 WT. The 1 MiB loopback incremental response moved from 3277.1 to 3156.8 microseconds. This single sequential comparison measures the defaults and includes timing variation. It cannot establish latency parity or attribute the increases to either branch. All twelve synthetic transfer cases completed on both revisions.

## Canonical upload and download operations

Compared the previous PR head be09adb2 with the canonical declaration changes on Windows CPython 3.13.14, holding Tigrcorn at b598b69. Apps and routers now use ops.upload and ops.download in the same operations sequence as other built-ins. The transfer adapter is selected when the operation is mounted. The synthetic peer, byte checks and timing boundaries were shared.

- [Alternating trials](canonical-transfer-paired.csv) use two warm Python processes on the same machine, one per checkout. Each process runs one warmup block per workload. Twenty rounds shuffle the twelve cases with seed 157 and alternate which revision runs first. Each block contains five exchanges, for 100 timed samples per revision per case. The columns show medians in microseconds. Negative changes are faster. All 64 MiB changes were between -0.2% and +3.2%. The largest slowdown was the 1 MiB WT upload at +4.5%. The largest improvement was the 1 MiB HTTP upload at -8.4%.
- [Three full runs per revision](canonical-transfer-comparison.csv) include the existing byte and invocation controls. Runs used old/new, new/old and old/new order. Each summary is the median of three run medians. These separate runs varied more widely. For example the 64 MiB WS download measured +24.45% here and +0.7% in alternating trials. No latency equivalence is claimed.
- Python profile events were counted in a separate exchange per case, using the same filename filter on both revisions. HTTP uploads removed nine events and downloads removed thirteen, independent of size. Persistent WS and WT events were unchanged. The three ordinary invocation controls also retained their counts per 80 commands. Counts include coroutine resumes. They exclude native work and server code.

These are synthetic ASGI transfer measurements with 64 KiB chunks. They include generating and checking data. They do not establish network or storage performance.

## Engine binding and transaction lifecycle

[Comparison by workload](engine-comparison.csv) against PR head 70263762 on Windows CPython 3.13, with Tigrcorn b598b69. Times are medians in microseconds. Positive percentages indicate higher latency.

- The command controls use 11 samples and a separate profile of 80 commands. All three retained their Tigrbl Python call counts. HTTP measured 91.3 to 85.8 µs, WS 71.8 to 69.5 µs and WT 89.5 to 96.3 µs. These short sequential runs are sensitive to host scheduling.
- The 12 handler-managed transfer cases use the alternating process protocol above. All retained the same Tigrbl call counts at both sizes. In the final run the median changes ranged from −6.3% to +3.6%. An earlier pass ranged from −19.3% to +5.0%. The data do not establish a handler speedup.
- [Engine benchmark](engine_transfers.py) exercises a real S3 session with an in-process SDK double and a 1 MiB HTTP object in 64 KiB chunks. [Raw paired samples](engine-samples.csv) use two warm processes. For each case, send each worker one warmup block of ten requests, then alternate the first worker for 40 blocks of ten, sending `next` after each case. Start both revisions with this script and `--worker` against their respective imports. The old worker uses the previous private session API and skips buffered cases. Empty cells indicate unsupported workloads. Running without arguments reports a standalone median and a separate main-thread Python profile including library calls and coroutine resumes. These counts use a broader filter than the handler controls.
- Incremental upload measured 827.6 to 944.8 µs and download 1923.1 to 2031.8 µs. The lifecycle added about 366 and 323 profile events respectively. Six additional whole-process runs per revision showed substantial variability, particularly for GET. Buffered upload and download measured 902.3 and 490.6 µs. This measures local ASGI dispatch, transaction work, copying and SDK thread handoff. It excludes network and remote storage latency. Multipart publication and rollback are covered by tests separately.


## Follow-up from ab2f6128 to 04e44075

[Stage deltas](transfer-optimization-stages.csv) include changes relative to the preceding retained implementation and the starting revision. [Repeated measurements and carrier probes](transfer-optimization-replays.csv) include the individual runs. Values are medians in microseconds. Calls count Python profile call events, including coroutine resumptions, in a separate sample. Native calls and other worker threads are excluded.

The table reports the median of three run medians per revision. Runs alternated order in pairs on Windows CPython 3.13.14. The replay used fresh processes and loaded the changed Python modules from the indicated revisions. Runs labelled final_0 use the original engine path and final_12 use the final implementation. Command cases use invocation_frames with 13 samples of 80 invocations. The 1 MiB cases use engine_transfers.py with 16 input blocks of 64 KiB, ten warmups and 100 timed samples. They exercise ASGI, an S3 session and an in-process synchronous client double. They exclude sockets and remote S3 latency.

| Workload | Start µs | Final µs | Start calls | Final calls |
|---|---:|---:|---:|---:|
| HTTP command | 85.2 | 86.0 | 357.01 | 357.01 |
| Persistent WS command | 73.9 | 71.6 | 311.43 | 311.43 |
| Persistent WT command | 87.2 | 92.4 | 366.64 | 366.64 |
| Incremental upload | 977.8 | 814.5 | 1528 | 1204 |
| Incremental download | 2563.9 | 1439.5 | 4441 | 3321 |
| Buffered upload | 905.9 | 785.7 | 1511 | 1187 |
| Buffered download | 463.4 | 408.0 | 1436 | 1112 |

Timing varied between processes. Incremental download ranged from 1704 to 3616 µs at baseline and 1395 to 1531 µs after. The original single-pass results show smaller gains and some buffered regressions. Command call counts remained stable. The batch preparation experiment (again_9 and again_10) saved no calls after preserving single policy access, so the final branch keeps the shared path. Its retained stage repeats the preceding measurements. The S3 stage was replayed with that shortcut removed.

The resolver prebinds the operation key and checks current registrations. Each transaction still has its own session, identity, completion and cleanup. Synchronous SDK calls use executor futures with context propagation. Opening and the first read share one worker submission, as do EOF and normal close. Data remains pull-driven. The client double and the buffered APIs can still copy payloads.

### Carrier probes

[Tigrcorn #81](https://github.com/tigrbl/tigrcorn/pull/81) provides the server changes. Live rows use HTTP/1.1 or persistent WS with 1 MiB and include the local client. H2c sizes are in the carrier name. HTTP buffered rows use plain body/response routes. WS uses framed data with a receipt, and the buffered upload handler joins received chunks. WS download uses the same chunks in both modes. These transport controls omit storage. The TLS H3 and persistent WT rows use local protocol clients and smaller payloads. No FastAPI WT adapter was measured. The separate verify3 run measured only two single-transfer 1 MiB H3 downloads per mode after the handshake fix, before the buffered server optimization. It is a completion check with substantial packet processing cost.

### Integration evidence

After merging master b98d2e5b into the PR worktree, both registered integration suites passed as part of 320 focused tests on Windows with CPython 3.13.14. The HTTP suite covers incremental execution before EOF, aborts, limits, provider-backed tables and canonical routes. The persistent suite exercises WS and WT byte operations. Run from pkgs/210_tests/tigrbl_tests with the workspace packages installed.

```sh
python -m pytest tests/i9n/test_incremental_transfers.py tests/i9n/test_persistent_transfers.py
```
