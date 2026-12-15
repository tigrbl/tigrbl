"""Run by piping this script to Python inside the serving image."""

import http.client
from importlib.metadata import distributions
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time


def create(connection, transport, name):
    request = {"name": name}
    if transport == "jsonrpc":
        request = {
            "jsonrpc": "2.0",
            "id": name,
            "method": "BenchmarkItem.create",
            "params": request,
        }
    path = "/items" if transport == "rest" else "/rpc"
    connection.request("POST", path, json.dumps(request), {"Content-Type": "application/json"})
    response = connection.getresponse()
    body = response.read()
    if not 200 <= response.status < 300:
        raise RuntimeError(f"{transport} returned HTTP {response.status}: {body!r}")
    result = json.loads(body)
    if transport == "jsonrpc":
        if result.get("jsonrpc") != "2.0" or result.get("id") != name:
            raise RuntimeError(f"invalid JSON-RPC envelope: {result!r}")
        result = result.get("result")
    if not isinstance(result, dict) or result.get("name") != name or type(result.get("id")) is not int:
        raise RuntimeError(f"{transport} returned an unexpected record: {result!r}")


def wait_for_first_request(server, connection):
    for _ in range(400):
        if server.poll() is not None:
            raise RuntimeError(f"server exited with status {server.returncode}")
        try:
            create(connection, "rest", "first")
        except ConnectionRefusedError:
            connection.close()
            time.sleep(0.025)
        else:
            return
    raise TimeoutError("server never accepted the first request")


def measure(connection, transport, warmup=50, requests=500):
    for index in range(warmup):
        create(connection, transport, f"{transport}-warm-{index}")
    latencies = []
    started = time.perf_counter()
    for index in range(requests):
        start = time.perf_counter()
        create(connection, transport, f"{transport}-{index}")
        latencies.append((time.perf_counter() - start) * 1000)
    elapsed = time.perf_counter() - started
    return {
        "warmup_requests": warmup,
        "timed_requests": requests,
        "requests_per_second": round(requests / elapsed, 2),
        "p95_ms": round(sorted(latencies)[math.ceil(requests * 0.95) - 1], 3),
    }


def check_errors(connection):
    for payload, expected in (
        ({"name": "initial", "id": -1}, 201),
        ({"name": "duplicate", "id": -1}, 409),
        ({}, 422),
        ({"name": "recovered", "id": -2}, 201),
    ):
        connection.request("POST", "/items", json.dumps(payload), {"Content-Type": "application/json"})
        response = connection.getresponse()
        body = response.read()
        if response.status != expected:
            raise RuntimeError(f"expected {expected}, received {response.status}: {body!r}")
    return 2


def main():
    if len(sys.argv) < 2:
        raise SystemExit("pass the serving command as arguments")
    command = sys.argv[1:]
    standalone = command[0] == "--standalone"
    if standalone:
        command = command[1:]
    guarded = command[0] == "--guarded"
    if guarded:
        command = command[1:]
    replay = command[0] == "--saved-plan"
    if replay:
        command = command[1:]
    if standalone:
        installed = sorted(dist.metadata["Name"] for dist in distributions())
        if installed != ["click", "h11", "tgpkhot", "uvicorn"]:
            raise RuntimeError(f"unexpected serving dependencies: {installed!r}")
        for module in ("tigrbl", "tigrbl_kernel", "items_parity_fixture", "Cython"):
            if find_spec(module) is not None:
                raise RuntimeError(f"source or build module installed: {module}")
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "items.sqlite3"
        proof = Path(directory) / "replay-proof.json"
        started = time.perf_counter()
        server = subprocess.Popen(
            command, env={
                **os.environ,
                "ITEMS_DATABASE": str(database),
                "TGPKHOT_DATABASE": str(database),
                "TIGRBL_REPLAY_PROOF": str(proof),
            }
        )
        connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=5)
        try:
            wait_for_first_request(server, connection)
            metrics = {"first_rest_success_ms": round((time.perf_counter() - started) * 1000, 2)}
            for transport in ("rest", "jsonrpc"):
                metrics[transport] = measure(connection, transport)
            rss = next(
                line for line in Path(f"/proc/{server.pid}/status").read_text().splitlines()
                if line.startswith("VmRSS:")
            )
            metrics["server_rss_bytes"] = int(rss.split()[1]) * 1024
            extra_rows = check_errors(connection)
            if guarded:
                connection.request(
                    "POST", "/items", '{"name":"blocked"}', {"Content-Type": "application/json"}
                )
                blocked = connection.getresponse()
                detail = {"detail": "<class 'ValueError'>: blocked"}
                if (blocked.status, json.loads(blocked.read())) != (400, detail):
                    raise RuntimeError("the REST hook rejection did not match the warm contract")
                metrics["rejected_hook_status"] = blocked.status
                connection.request(
                    "POST",
                    "/rpc",
                    json.dumps({
                        "jsonrpc": "2.0", "id": 20, "method": "BenchmarkItem.create",
                        "params": {"name": "blocked"},
                    }),
                    {"Content-Type": "application/json"},
                )
                blocked = connection.getresponse()
                expected = {
                    "jsonrpc": "2.0", "id": 20,
                    "error": {"code": -32602, "message": "Invalid params", "data": detail},
                }
                if (blocked.status, json.loads(blocked.read())) != (200, expected):
                    raise RuntimeError("the JSON-RPC hook rejection did not match the warm contract")
                create(connection, "rest", "after-rollback")
                extra_rows += 1
            with sqlite3.connect(database) as db:
                rows = db.execute("SELECT COUNT(*) FROM benchmark_item").fetchone()[0]
                original = db.execute("SELECT name FROM benchmark_item WHERE id = -1").fetchone()
            if original != ("initial",):
                raise RuntimeError("duplicate request changed the original row")
            expected = 1 + extra_rows + sum(
                metrics[transport]["warmup_requests"] + metrics[transport]["timed_requests"]
                for transport in ("rest", "jsonrpc")
            )
            if rows != expected:
                raise RuntimeError(f"expected {expected} persisted records, got {rows}")
            metrics["persisted_rows"] = rows
            metrics["error_paths_verified"] = ["duplicate key", "required field", "write after failure"]
            if replay:
                connection.request("GET", "/tigrblparitybenchmarkitem/1")
                response = connection.getresponse()
                if (response.status, json.loads(response.read())) != (200, {"id": 1, "name": "first"}):
                    raise RuntimeError("Replayed templated REST binding returned an unexpected result")
                results = json.loads(proof.read_text(encoding="utf-8"))
                if results["compiler_calls"] or not results["bootstrap_from_artifact"]:
                    raise RuntimeError("Replay did not serve using only the packaged bootstrap and saved plan")
                results["templated_rest_request_verified"] = True
                metrics["replay"] = results
            if standalone:
                metrics["installed_distributions"] = installed
                artifact = Path(command[command.index("--program") + 1])
                metrics["artifact_bytes"] = artifact.stat().st_size
                if artifact.read_bytes()[:4] != b"\x7fELF":
                    raise RuntimeError("the artifact is not an ELF native library")
        finally:
            connection.close()
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        if replay:
            final_audit = json.loads(proof.read_text(encoding="utf-8"))
            if final_audit["compiler_calls"]:
                raise RuntimeError(f"Compiler calls during replay: {final_audit['compiler_calls']}")
        print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
