# Protocol conformance

The canonical dispatch tests compare compiled operation identity, results and hooks across HTTP, WebSocket and fragmented WebTransport input. They also check raw and packed composition, repeated hooks, notification suppression, method isolation and HTTP/WebSocket hook timing. These ASGI tests complement the live browser tests.

Run from the Tigrbl repository root. Use an isolated Python 3.13 workspace with the
repository test dependencies, all workspace packages, and Chrome installed.
The normal run exercises record composition. Set `TIGRBL_CONFORMANCE=1` to
require optional providers and start local TCP and UDP servers. In that mode
missing client packages or browsers fail the run. The browser is headless and
uses a temporary profile. Only the generated loopback certificate is trusted.

## Reproduce the cross-repository run

Use the matching peer sources. This run used Tigrcorn
`01e6aad82871fc73726048014b7dd8a21d64c46b` and tigr-asgi-contract
`1aeda2e5d5022c75f88c7aa3152f6e0d24804288`.
The following PowerShell example assumes those checkouts are siblings.
The target directory keeps the peer wheels separate from the workspace.

```powershell
uv sync --all-packages --locked
$python = ".venv/Scripts/python.exe"
$peers = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
$env:TIGRCORN_SOURCE_ROOT = (Resolve-Path ../tigrcorn).Path
$env:TIGR_ASGI_CONTRACT_ROOT = (Resolve-Path ../tigr-asgi-contract).Path
$packages = Get-ChildItem ../tigrcorn/pkgs -Directory | ForEach-Object { $_.FullName }
uv pip install --python $python --target $peers --no-deps ../tigr-asgi-contract/packages/contract-py ../tigrcorn @packages
uv pip install --python $python --target $peers "httpx[http2]==0.27.2" websockets==16.0 aioquic==1.9.2 playwright==1.65.3 cryptography==51.0.1 msgpack==1.2.4 cbor2==6.3.0 protobuf==6.33.6
$env:PYTHONPATH = $peers
$env:TIGRBL_CONFORMANCE = "1"
$tests = "pkgs/210_tests/tigrbl_tests/tests"
& $python -m pytest -q "$tests/conformance" "$tests/i9n/test_webtransport_tigrcorn_bridge.py" "$tests/i9n/test_webtransport_tigrcorn_session_multiplexing.py" "$tests/i9n/test_realtime_session_terminal_cleanup.py" pkgs/013_application_framing/tigrbl_framing_multipart/tests "$tests/unit/runtime/test_contract_classification_drift_guard.py" pkgs/170_examples/transport_surface_matrix_demo/tests/test_transport_surface_matrix_demo_tigrcorn_e2e_matrix.py
```

## What the checks establish

- Eight serialization formats cross seven record boundary choices. Each case checks
  externally derived bytes. Stream cases test every cut position, coalescing
  and truncation. Single-message and datagram readers preserve message boundaries.
- Python email produces and consumes nested MIME independently of the provider.
  HTTPX uploads a form to a Tigrbl handler. The separate multipart tests cover
  cancellation, malformed input, limits and incremental delivery.
- HTTPX verifies HTTP/1.1 and HTTP/2 separately. aioquic performs an HTTP/3 GET.
  HTTP and WebSocket clients invoke the demo's Message.create operation.
  WS and WSS check concurrent sessions, rejected offers and reconnects.
- Chrome runs native WebSocket, WebTransport stream and datagram calls. The
  stream case verifies pre-handler, reassembled body and post-handler order.
  The identity fixture checks two WebTransport sessions on one QUIC connection.
- A deterministic test interleaves 32 readers and checks reset and session
  buffer cleanup. It measures retained payload bytes, not process RSS.

These checks do not certify third-party subprotocol extensions, sustained load,
packet loss recovery, or non-Chromium browsers. The upload check does not imply
that HTTP ingress streams every part to application code.

## Multipart memory probe

Run `python pkgs/210_tests/tigrbl_tests/tests/conformance/multipart_memory.py`
in the same environment. It feeds 2 MiB and 48 MiB in 64 KiB parts and discards
each completed result. The reported peak covers Python allocations during parsing.
Large individual parts, retained results and nested containers have different
memory costs.
