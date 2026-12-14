"""Hooked RPC scope lifetime benchmark. Run with python identity_lifetimes.py."""

import asyncio
import json
import statistics
import time

from tigrcorn_asgi.scopes.identity import transport_identity
from tigrbl_execution_ladder import build_app, exchange


class Probe:
    def __init__(self, tracing, *, trace_atoms=True):
        self.hits = self.events = self.requests = self.atoms = 0
        self.app = build_app()
        if tracing:
            self.app.trace_sink = self.trace
            self.app.trace_atoms = trace_atoms
            self.app.runtime.trace_sink = self.trace
            self.app.runtime.trace_atoms = trace_atoms
        hooks = self.app.tables["Probe"].hooks.create
        # The benchmark table is shared across app instances. Keep exactly one hook.
        hooks.PRE_HANDLER = [self.hook]

    def trace(self, kind, *args, **kwargs):
        self.events += 1
        if kind == "Atom":
            self.atoms += 1

    async def hook(self, ctx):
        self.hits += 1

    async def __call__(self, scope, receive, send):
        self.requests += 1
        if self.mode != "fallback":
            rid = str(self.requests)
            if scope["type"] == "http":
                extension = transport_identity(self.connection, request_id=rid)
            else:
                extension = transport_identity("conn", transport_session_id="s")
            scope["extensions"] = extension
        await self.app(scope, receive, send)


class BatchProbe(Probe):
    """Count raw atom timings without formatting individual events."""

    def capture_atoms(self, transport, identity, anchor, records, formatter):
        self.atoms += len(records)


async def measure(tracing, blocks=15, count=100, *, trace_atoms=True, batch=False):
    probe = (BatchProbe if batch else Probe)(tracing, trace_atoms=trace_atoms)
    counts = {}
    modes = {
        "fallback": "rpc",
        "supplied": "rpc",
        "ws": "ws_persistent",
        "wt": "wt_persistent",
    }
    try:
        from tigrcorn_asgi.scopes.identity import bind_connection
    except ImportError:
        bound = None
    else:
        bound = bind_connection("conn")
        if not isinstance(bound, str):
            modes["bound"] = "rpc"
    samples = {key: [] for key in modes}
    for i in range(blocks + 2):
        keys = list(modes)
        keys = keys[i % len(keys) :] + keys[: i % len(keys)]
        for mode in keys if i % 2 else reversed(keys):
            probe.mode = mode
            probe.connection = bound if mode == "bound" else "conn"
            carrier = modes[mode]
            hits, events, atoms = probe.hits, probe.events, probe.atoms
            started = time.perf_counter_ns()
            if carrier == "rpc":
                for _ in range(count):
                    await exchange(probe, carrier)
            else:
                await exchange(probe, carrier, count=count)
            elapsed = (time.perf_counter_ns() - started) / 1000 / count
            assert probe.hits - hits == count
            assert (probe.events > events) == tracing, (mode, tracing, probe.events)
            recorded = probe.atoms - atoms
            if tracing and trace_atoms:
                assert recorded >= count, (mode, tracing, recorded)
            else:
                assert recorded == 0
            counts[mode] = recorded / count
            if i >= 2:
                samples[mode].append(elapsed)
    return {
        k: {"median_us": statistics.median(v), "blocks": v, "atoms_per_rpc": counts[k]}
        for k, v in samples.items()
    }


def ingress(tracing, count=500, blocks=15):
    """Time only ingress binding, excluding scope creation and ASGI response I/O."""
    from tigrcorn_asgi.scopes.identity import bind_connection
    from tigrcorn_asgi.send.collector import HTTPResponseCollector
    from tigrbl_atoms.atoms.transport.asgi_channel import bind_asgi_ingress
    from tigrbl_atoms.protocol_scope import project_asgi_scope

    bound = bind_connection("conn")
    if isinstance(bound, str):
        raise RuntimeError(
            "Install the binding-enabled tigr-asgi-contract for this comparison"
        )
    samples = {name: [] for name in ("fallback", "supplied", "bound", "bound_direct")}

    def trace(*args, **kwargs):
        pass

    sink = trace if tracing else None
    for i in range(blocks + 2):
        modes = list(samples)
        for mode in modes[i % 4 :] + modes[: i % 4]:
            inputs = []
            for j in range(count):
                scope = {
                    "type": "http",
                    "path": "/rpc",
                    "headers": [(b"content-type", b"application/json")],
                }
                if mode != "fallback":
                    scope["extensions"] = transport_identity(
                        "conn" if mode == "supplied" else bound, request_id=str(j)
                    )
                inputs.append(
                    (scope, project_asgi_scope(scope), HTTPResponseCollector())
                )
            started = time.perf_counter_ns()
            for scope, projection, send in inputs:
                result = bind_asgi_ingress(
                    scope, projection, send, sink, request_bound=mode == "bound_direct"
                )
            elapsed = (time.perf_counter_ns() - started) / 1000 / count
            assert (result is send) == (mode == "bound_direct" and not tracing)
            if i >= 2:
                samples[mode].append(elapsed)
    return {
        k: {"median_us": statistics.median(v), "blocks": v} for k, v in samples.items()
    }


async def main():
    results = {
        str(flag): {"rpc": await measure(flag), "ingress": ingress(flag)}
        for flag in (False, True)
    }
    results["events_only"] = {"rpc": await measure(True, trace_atoms=False)}
    results["batched_atoms"] = {"rpc": await measure(True, batch=True)}
    print(json.dumps(results))


if __name__ == "__main__":
    asyncio.run(main())
