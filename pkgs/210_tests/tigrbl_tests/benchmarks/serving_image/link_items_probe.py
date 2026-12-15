"""Report object-link readiness for the unchanged Items benchmark fixture."""

import argparse
import asyncio
from collections import Counter
from functools import cache
from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
import json
from pathlib import Path
import sys
import sysconfig
from tempfile import TemporaryDirectory

from tigrbl_kernel import capture_executable_graph
from tigrbl_kernel.executable.ir import ReferenceKind
from tigrbl_kernel.executable.link import link_executable_graph, linker_report


@cache
def _stdlib_spec(name):
    # Probe the base interpreter's libraries without importing modules or
    # granting packages from the build environment's site-packages.
    if name.split(".", 1)[0] not in sys.stdlib_module_names:
        return None
    if "." in name:
        parent = _stdlib_spec(name.rsplit(".", 1)[0])
        paths = parent.submodule_search_locations if parent is not None else None
        if paths is None:
            return None
    else:
        library = sysconfig.get_path("stdlib")
        paths = [library, str(Path(library) / "lib-dynload")]
    return (
        BuiltinImporter.find_spec(name)
        or FrozenImporter.find_spec(name)
        or PathFinder.find_spec(name, paths)
    )


def _declared_modules(graph):
    names = set()
    for item in graph.nodes:
        if item.kind == "module":
            names.add(vars(item.value).get("__name__", ""))
        if item.code:
            for block in item.code.blocks:
                for ins in block.instructions:
                    if ins.opcode == "IMPORT_NAME":
                        names.update(
                            ref.value for ref in ins.references if ref.kind is ReferenceKind.NAME
                        )
    return tuple(sorted(name for name in names if type(name) is str and _stdlib_spec(name)))


async def run(include_blockers):
    from items_parity_fixture import build_app, dispose_app, initialize_app

    with TemporaryDirectory() as directory:
        app = build_app(Path(directory) / "items.sqlite")
        try:
            await initialize_app(app)
            graph = capture_executable_graph(app)
            modules = _declared_modules(graph)
            program = link_executable_graph(graph, target_modules=modules)
            report = linker_report(program, include_blockers=include_blockers)
            report.update({
                "fixture": "unchanged Items",
                "operations": len(graph.plan.opmeta),
                "dispatch_selectors": len(graph.plan.opkey_to_meta),
                "templated_rest_bindings": len(graph.plan.proto_indices["http.rest"]["templated"]),
                "declared_target_modules": modules,
                "startup_modules": dict(Counter(
                    row.payload[0] for row in program.records
                    if row.recipe in {"import_module", "resolve_native_symbol"}
                )),
                "python": sys.version.split()[0],
                "readiness_scope": "Object relocation analysis. Startup recipes and native emission are not executed.",
            })
            return report
        finally:
            await dispose_app(app)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-blockers", action="store_true")
    options = parser.parse_args()
    print(json.dumps(asyncio.run(run(options.all_blockers)), sort_keys=True))
