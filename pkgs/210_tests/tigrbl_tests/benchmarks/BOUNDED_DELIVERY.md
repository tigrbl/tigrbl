# Bounded delivery follow-up

Run these commands from this directory with the two source workspaces on the Python path. The WT probe takes the path of the companion Tigrcorn checkout including its tests.

    python delivery_profile.py matrix.csv --provided
    python delivery_profile.py long.csv --h3-only --h3-kib 1024
    python delivery_profile.py wt.csv --wt-root /path/to/tigrcorn
    python buffered_s3_profile.py

Only the first command uses the provided-only HTTP/1.1 validator policy. Add --consume to compare HTTP and WS blocks without a final join. The WT client validates each stream through FIN, runs two warmups and six measured exchanges, then counts Python calls separately on the ninth. WT totals cover both endpoints. Category columns are blank where attribution is unavailable.

## Persistent HTTP/3 results

| Implementation | Median ms | Change | Call events | Server calls |
|---|---:|---:|---:|---:|
| base | 466.92 | +0.0% | 697,556 | 347,581 |
| default | 293.75 | -37.1% | 682,977 | 336,736 |
| native | 187.83 | -59.8% | 612,234 | 329,045 |

Each row summarizes three interleaved fresh processes on Windows. Each process establishes one TLS connection, warms up four times, validates 25 timed 1 MiB incremental downloads with 1 KiB application parts, then profiles one more exchange. Values are medians of the three run medians or profiles. The same corrected client drives timers and sends queued credit and ACK frames on all revisions. Base loads the original production sources from Tigrcorn 0420312 and Tigrbl 98c235b5. Default uses the updated pair. Native enables optional packet protection on both endpoints. Client and server share an event loop. Call counts include coroutine resumptions and exclude native internals. Results include the benchmark client and cannot establish network latency or isolated server performance.

The largest improvement in the stage sweep came from maintaining ACK ranges incrementally. The separate recovery pass change reduced event counts and measured slower in that sweep. Small deltas fluctuate. No loss-injection, WAN or production load claim is made.

## Evidence and limits

[Paired HTTP/3](bounded-delivery-paired.csv) contains the repeated comparisons. [Stage sweep](bounded-delivery-stages.csv) includes all carriers in the original matrix with signed differences from the previous and first measurement for that workload. Stage 0 retains the earlier manual ACK client for the 32 KiB case. Stage 1 is the corrected 1 MiB baseline. The native option is on from stage 5 onward. Stages 6 and 9 introduce no production changes in this matrix and illustrate timing variability. The stage 7 WS profiles fell from 3,096 to 2,952 calls for downloads. Buffered WS latency rose from 1.15 to 1.26 ms in that comparison.

[WT samples](bounded-wt.csv) summarize the final native pair. [S3 components](buffered-s3-components.csv) compare four runs per revision with 20 warmups and 300 measured buffered GETs each. The ASGI probe times one executor submission using a synchronous in-process client double. Medians were 394.5 µs before and 408.9 µs after. The updated pair spent 25.0 µs reaching the worker, 3.1 µs executing its read and 76.3 µs resuming. The remaining 300.1 µs includes application and session work. Component medians need not sum to the total. Runs overlap and the buffered GET path still hands off once. These measurements do not identify the cause of the remaining difference.

## Ownership

Managed buffered HTTP downloads already return one body. Managed WS downloads slice immutable views only on negotiated lanes. Standard ASGI peers retain bytes. Small records, tracing and compression keep their compatible framing paths. The operation chain, session release and transaction boundaries are unchanged. See [contract PR 33](https://github.com/tigrbl/tigr-asgi-contract/pull/33).
