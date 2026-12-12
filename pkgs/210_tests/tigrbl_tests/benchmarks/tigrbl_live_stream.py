"""Local QUIC benchmark using Tigrcorn's own integration client and ephemeral certificates.

Set TIGRCORN_SOURCE_ROOT to the matching checkout and install its QUIC dependencies.
Measurements include the connection handshake, stream echo and connection close.
"""

import asyncio
from importlib.util import spec_from_file_location, module_from_spec
import json
import os
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tigrbl_owned_streams import echo_app


async def run(root):
    repo = Path(os.environ["TIGRCORN_SOURCE_ROOT"])
    for src in (repo / "src", *(path / "src" for path in (repo / "pkgs").glob("*"))):
        if src.exists():
            sys.path.insert(0, str(src))
    from tigrcorn.config.load import build_config
    from tigrcorn.server.runner import TigrCornServer
    from tigrcorn.transports.quic.handshake import generate_self_signed_certificate

    spec = spec_from_file_location(
        "wt_probe", repo / "tests/fixtures_third_party/wt_stream_client.py"
    )
    client = module_from_spec(spec)
    sys.modules[spec.name] = client
    spec.loader.exec_module(client)

    counts = dict(operations=0, records=0)
    app, plan = echo_app("stream", counts)
    cert, key = generate_self_signed_certificate("server.example")
    certfile, keyfile = root / "cert.pem", root / "key.pem"
    certfile.write_bytes(cert)
    keyfile.write_bytes(key)
    server = TigrCornServer(
        app,
        build_config(
            transport="udp",
            host="127.0.0.1",
            port=0,
            lifespan="off",
            http_versions=["3"],
            protocols=["webtransport"],
            ssl_certfile=str(certfile),
            ssl_keyfile=str(keyfile),
            webtransport_path="/wt",
            webtransport_origins=["https://localhost:8088"],
        ),
    )
    await server.start()
    times = []
    try:
        port = server._listeners[0].transport.get_extra_info("sockname")[1]
        for i in range(11):
            payload = plan.encode(f"probe-{i:010}")
            start = perf_counter_ns()
            result = await client.probe_wt_stream(
                "127.0.0.1", port, trusted_certificates=[cert], payload=payload
            )
            times.append((perf_counter_ns() - start) / 1e6)
            assert result.status == 200 and result.body == payload, (
                result.body,
                counts,
            )
        assert counts == dict(operations=11, records=11)
        print(
            json.dumps(
                dict(
                    case="live_quic",
                    counts=counts,
                    ms=median(times[1:]),
                    blocks=times[1:],
                )
            )
        )
    finally:
        await server.close()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp)))
