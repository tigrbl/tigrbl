"""Compiler reports independent of native emission."""

import json
from pathlib import Path
from types import FunctionType, MethodType

from .compiler import analyze, inventory


def write_discovery_report(program, path: Path, *, dependencies=None, error=None, preflight=None, audit=False) -> None:
    graph = program.graph
    callables = []
    for index in graph.callable_nodes:
        node = graph.nodes[index]
        value = node.value
        row = {"node": index, "kind": node.kind}
        if type(value) is MethodType:
            function = graph.nodes[dict(node.references)["function"]]
            value = value.__func__
        else:
            function = node
        if type(value) is FunctionType:
            name = f"{value.__module__}.{value.__qualname__}"
            code_node = dict(function.references)["code"]
            code = graph.nodes[code_node].code
            row["closure_cells"] = len(value.__closure__ or ())
            row["exception_regions"] = len(code.handlers)
        elif isinstance(value, type):
            name = type.__getattribute__(value, "__qualname__")
        else:
            name = type(value).__qualname__
        callables.append({**row, "name": name})
    path.write_text(json.dumps({
        **(analyze(program) if audit else {"inventory": inventory(program)}),
        "roots": dict(graph.roots),
        "objects": len(graph.nodes),
        "operations": len(graph.plan.opmeta),
        "callables": callables,
        "closures": sum(node.kind == "function" and bool(node.value.__closure__) for node in graph.nodes),
        "code_with_exception_regions": sum(bool(node.code and node.code.handlers) for node in graph.nodes),
        "inner_methods": [call.method for call in graph.inner_calls],
        "dispatch_issues": graph.dispatch_issues,
        "native_dependencies": {} if dependencies is None else dependencies.report(),
        "native_emission_error": error,
        "native_preflight": preflight,
    }, sort_keys=True) + "\n", encoding="utf-8")
