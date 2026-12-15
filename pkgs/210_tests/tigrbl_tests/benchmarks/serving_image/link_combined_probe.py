"""Attempt the standalone link of the combined transport and lifecycle fixture."""

import argparse
import ctypes
import json
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory

from link_items_probe import _declared_modules
from replay_surface_fixture import app
from tigrbl_kernel import capture_executable_graph
from tigrbl_kernel.executable.link import linker_report, link_executable_graph
from tigrbl_kernel.executable.native_dispatch import emit_inner_dispatch_c


def link_combined():
    graph = capture_executable_graph(app, max_nodes=400_000)
    program = link_executable_graph(graph, target_modules=_declared_modules(graph))
    return graph, program


def verify_native_dispatch(program):
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise RuntimeError("This native dispatch check requires Linux/amd64")
    with TemporaryDirectory() as directory:
        source = Path(directory) / "dispatch.c"
        binary = source.with_suffix(".so")
        source.write_text(emit_inner_dispatch_c(program), encoding="utf-8")
        subprocess.run(
            ["cc", "-std=c99", "-Werror", "-Os", "-shared", "-fPIC", "-o", str(binary), str(source)],
            check=True,
        )
        find = ctypes.CDLL(str(binary)).tgpkhot_find_inner
        find.argtypes = [ctypes.c_char_p, ctypes.c_size_t] * 3
        find.restype = ctypes.c_uint32

        def lookup(protocol, path, method):
            fields = (protocol.encode(), path.encode(), method.encode())
            return find(*(value for field in fields for value in (field, len(field))))

        for call in program.inner_calls:
            assert lookup(call.protocol, call.path, call.method) == call.operation, call
        assert lookup("", "", "") == 0xFFFFFFFF
        return {"elf_bytes": binary.stat().st_size, "methods_verified": len(program.inner_calls), "misses_verified": 1}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-native-dispatch", action="store_true")
    args = parser.parse_args()
    graph, program = link_combined()
    report = linker_report(program)
    report.update(
        platform=f"{platform.system()}/{platform.machine()}",
        operations=len(graph.plan.opmeta),
        lowered_code_graphs=sum(node.code is not None for node in graph.nodes),
    )
    if args.check_native_dispatch:
        report["native_dispatch_section"] = verify_native_dispatch(program)
    print(json.dumps(report, sort_keys=True), flush=True)
    program.require_resolved()


if __name__ == "__main__":
    main()
