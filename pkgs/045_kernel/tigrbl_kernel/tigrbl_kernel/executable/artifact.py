"""Build one loadable native artifact for the Linux/amd64 runner ABI."""

import os
from dataclasses import replace
from types import FunctionType, MappingProxyType
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

from .compiler import Backend, prepare
from .emit_c import CBackend, UnsupportedNativeCode
from .report import write_discovery_report
from .graph import _capture, capture_app
from .native_deps import NativeDependencies
from .native_diagnostics import NativeDiagnostics, NativePreflightError
from .resources import NativeResources


def build_native_artifact(
    app, output: Path, *, compiler: str = "cc", kernel=None, discovery_report: Path | None = None,
    resources=(), verify=None,
) -> Path:
    target_supported = (sys.implementation.name, sys.version_info[:2], platform.system(), platform.machine()) == (
        "cpython", (3, 13), "Linux", "x86_64",
    )
    if not target_supported and discovery_report is None:
        raise ValueError("Native export requires a Linux/amd64 CPython 3.13 build environment")
    graph = capture_app(kernel, app, max_nodes=None, include_native_state=target_supported)
    program = prepare(graph)
    if discovery_report is not None:
        report_path = discovery_report.resolve()
        if report_path == output.resolve():
            raise ValueError("The discovery report and artifact must have distinct paths")
        if not target_supported:
            write_discovery_report(program, report_path)
    if not target_supported:
        raise ValueError("Native export requires a Linux/amd64 CPython 3.13 build environment")
    files = NativeResources(resources)
    units, snapshots, module_writes = {}, {}, set()
    try:
        while True:
            dependencies = NativeDependencies()
            diagnostics = NativeDiagnostics(graph)
            diagnostics.import_units = units
            diagnostics.snapshot_cache = snapshots
            diagnostics.compiler = compiler
            diagnostics.module_writes = module_writes
            backend: Backend = CBackend(files, dependencies, diagnostics)
            previous = set(units)
            previous_writes = len(module_writes)
            try:
                emitted = backend.emit(program)
            except NativePreflightError:
                if previous == units.keys() and not diagnostics.import_roots and previous_writes == len(module_writes):
                    raise
            if previous == units.keys() and not diagnostics.import_roots:
                if previous_writes == len(module_writes):
                    break
                continue
            # Add dependencies revealed by imports, callables and cache entries.
            # Identity, globals, weak ownership and mutation analysis must
            # see their dependencies before any native code is published.
            from .weak_owners import link_namespace_owners
            extra = {
                f"initializer:{key}": FunctionType(units[key].code, units[key].namespace)
                for key in sorted(units.keys() - previous)
            }
            extra.update(diagnostics.import_roots)
            roots, nodes = _capture(extra, None, include_native_state=True, existing=graph.nodes)
            graph = replace(graph, roots=MappingProxyType({**graph.roots, **roots}), nodes=nodes)
            graph = link_namespace_owners(graph, None)
            program = prepare(graph)
    except UnsupportedNativeCode as exc:
        preflight = exc.report if isinstance(exc, NativePreflightError) else diagnostics.report()
        preflight["passed"] = False
        if discovery_report is not None:
            write_discovery_report(program, report_path, dependencies=dependencies, error=str(exc), preflight=preflight)
        raise UnsupportedNativeCode(
            f"discovered {len(graph.callable_nodes)} callable objects and "
            f"{len(graph.plan.opmeta)} kernel operations before emission; {exc}"
            + (f"; details in {report_path}" if discovery_report is not None else "; use --discovery-report for details")
        ) from exc
    if discovery_report is not None:
        write_discovery_report(program, report_path, dependencies=dependencies, preflight=diagnostics.report())
    runtime = Path(__file__).with_name("native_runtime.c").read_text(encoding="utf-8")
    if diagnostics.analysis["populated_caches"]:
        runtime += "\n" + Path(__file__).with_name("cache_state.c").read_text(encoding="utf-8")
    output = Path(output).resolve()
    with TemporaryDirectory(dir=output.parent) as directory:
        source = Path(directory) / "program.c"
        result = Path(directory) / "app.bin"
        source.write_text(runtime + "\n" + emitted, encoding="utf-8")
        subprocess.run(
            [compiler, "-std=c99", "-Os", "-shared", "-fPIC", "-fvisibility=hidden",
             "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", "-Wl,--strip-all",
             "-I", sysconfig.get_path("include"), "-o", str(result), str(source)],
            check=True,
        )
        dependencies.append_to(result)
        if verify is not None:
            verify(result)
        os.replace(result, output)
    return output
