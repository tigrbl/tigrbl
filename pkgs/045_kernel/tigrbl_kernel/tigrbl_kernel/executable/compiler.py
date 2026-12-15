"""Compiler input shared by analysis and native backends. No code generation here."""

from collections import Counter
from dataclasses import dataclass
import inspect
from typing import Protocol

from .flow import block_depths
from .reachability import Reachability
from .source_audit import source_coverage
from .graph import ExecutableGraph
from .link import link_executable_graph, linker_report


@dataclass(frozen=True, slots=True)
class CodeUnit:
    node: int
    functions: tuple[int, ...]
    requirements: frozenset[str]


@dataclass(frozen=True, slots=True)
class Program:
    graph: ExecutableGraph
    units: tuple[CodeUnit, ...]
    edges: int
    reachability: Reachability


class Backend(Protocol):
    def emit(self, program: Program) -> str:
        """Return native build input or reject unsupported semantics."""


_FLAGS = {
    inspect.CO_GENERATOR: "generator",
    inspect.CO_COROUTINE: "coroutine",
    inspect.CO_ASYNC_GENERATOR: "async_generator",
    inspect.CO_ITERABLE_COROUTINE: "iterable_coroutine",
    inspect.CO_VARARGS: "varargs",
    inspect.CO_VARKEYWORDS: "varkw",
}


def prepare(graph: ExecutableGraph) -> Program:
    """Group captured functions by code identity, never by equality or name."""
    owners = {i: [] for i, node in enumerate(graph.nodes) if node.code is not None}
    edges = 0
    for i, node in enumerate(graph.nodes):
        for label, target in node.references:
            if not 0 <= target < len(graph.nodes):
                raise ValueError(f"Invalid reference {i}.{label} -> {target}")
            edges += 1
        if node.kind == "function":
            code = dict(node.references).get("code")
            if code not in owners or graph.nodes[code].value is not node.value.__code__:
                raise ValueError(f"Missing or mismatched function body at node {i}")
            owners[code].append(i)

    units = []
    for index, bindings in owners.items():
        body = graph.nodes[index].code
        source = body.source
        requirements = {name for flag, name in _FLAGS.items() if source.co_flags & flag}
        if source.co_kwonlyargcount:
            requirements.add("keyword_only")
        if source.co_posonlyargcount:
            requirements.add("positional_only")
        if source.co_cellvars or source.co_freevars:
            requirements.add("cells")
        if body.handlers:
            requirements.add("exceptions")
        for fn in bindings:
            value = graph.nodes[fn].value
            if value.__defaults__ or value.__kwdefaults__:
                requirements.add("defaults")
        units.append(CodeUnit(index, tuple(bindings), frozenset(requirements)))
    return Program(graph, tuple(units), edges, Reachability(graph))


def inventory(program: Program) -> dict:
    """Account for nested code even when it has no live function object yet."""
    opcodes = Counter()
    requirements = Counter()
    rows = []
    depth_errors = {}
    reachable_blocks = 0
    for unit in program.units:
        body = program.graph.nodes[unit.node].code
        try:
            reachable_blocks += len(block_depths(body))
        except ValueError as exc:
            depth_errors[str(unit.node)] = str(exc)
        requirements.update(unit.requirements)
        opcodes.update(ins.opcode for block in body.blocks for ins in block.instructions)
        rows.append({
            "node": unit.node, "functions": unit.functions, "name": body.source.co_qualname,
            "requirements": sorted(unit.requirements),
        })
    return {
        "scope": "captured graph only",
        "reachability": program.reachability.report(),
        "references": program.edges,
        "reachable_blocks_with_depth": reachable_blocks,
        "stack_errors": depth_errors,
        "nodes_by_kind": dict(Counter(node.kind for node in program.graph.nodes)),
        "functions_indexed": sum(len(unit.functions) for unit in program.units),
        "code_objects": len(rows),
        "code_without_live_function": sum(not unit.functions for unit in program.units),
        "requirements_by_code": dict(requirements),
        "opcodes": dict(opcodes),
        "units": rows,
    }


def analyze(program: Program) -> dict:
    """Audit the portable object plan independently of any native emitter."""
    linked = link_executable_graph(program.graph)
    return {
        "inventory": inventory(program),
        "source_coverage": source_coverage(program),
        "object_link": linker_report(linked, include_blockers=True),
    }
