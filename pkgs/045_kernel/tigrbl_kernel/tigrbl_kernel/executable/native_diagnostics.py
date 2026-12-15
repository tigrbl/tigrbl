"""Diagnostics from the native export worklist."""

from collections import Counter, deque
import dis
from types import CodeType, FunctionType


def call_site(code, offset):
    """Record the initial argument loads without exposing literal contents."""
    ops = iter(dis.get_instructions(code))
    op = next((item for item in ops if item.offset == offset), None)
    if not op or op.opname != "LOAD_GLOBAL" or not op.arg & 1:
        return None
    parameters = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
    site = {"file": code.co_filename, "line": op.positions.lineno,
            "name": op.argval, "inputs": []}
    for item in ops:
        if item.is_jump_target or item.opname.startswith(("CALL", "RETURN", "JUMP", "POP_JUMP")):
            break
        if item.opname == "LOAD_CONST":
            site["inputs"].append({"constant_type": type(item.argval).__name__})
        elif item.opname.startswith("LOAD_"):
            names = item.argval if type(item.argval) is tuple else (item.argval,)
            for name in names:
                if type(name) is str:
                    source = "parameter" if "FAST" in item.opname and name in parameters else item.opname
                    site["inputs"].append({"kind": source, "name": name})
        else:
            site["inputs"].append({"operation": item.opname})
        if len(site["inputs"]) >= 16:
            break
    return site


class UnsupportedNativeCode(ValueError):
    """An instruction or dependency has no behavior-preserving native lowering."""


class NativePreflightError(UnsupportedNativeCode):
    def __init__(self, report):
        self.report = report
        blockers = report["blockers"]
        super().__init__(f"{len(blockers)} native export blockers; first: {blockers[0]['detail']}")


class NativeDiagnostics:
    def __init__(self, graph):
        self.graph = graph
        self.nodes = {} if graph is None else {id(node.value): i for i, node in enumerate(graph.nodes)}
        self.blockers = {}
        self.lowering_symbols = {}
        self.active_symbol = None
        self.functions_checked = 0
        self.startup_objects_checked = 0
        self.resource_snapshots = []
        self.cache_states = []
        self.import_units = {}
        self.import_roots = {}
        self.module_writes = set()
        self.snapshot_cache = {}
        self.analysis = Counter()
        self.identity_edges = []
        self.target_sets = {}

    def add(self, stage, value, detail, *, offset=None, opcode=None):
        node = self.nodes.get(id(value))
        row = {"stage": stage, "node": node, "detail": str(detail)}
        if offset is not None:
            row.update(offset=offset, opcode=opcode)
            code = value.__code__ if type(value) is FunctionType else value
            if opcode == "LOAD_GLOBAL" and type(code) is CodeType:
                if site := call_site(code, offset):
                    row["site"] = site
        key = (stage, node, str(detail), offset)
        self.blockers.setdefault(key, row)
        if stage == "lowering" and self.active_symbol is not None:
            self.lowering_symbols.setdefault(key, set()).add(self.active_symbol)

    def report(self):
        parents = {}
        if self.graph is not None and self.blockers:
            pending = deque()
            for label, node in self.graph.roots.items():
                if node not in parents:
                    parents[node] = (None, label)
                    pending.append(node)
            while pending:
                node = pending.popleft()
                record = self.graph.nodes[node]
                fields = {}
                if record.kind in {"mapping", "instance"}:
                    for label, target in record.references:
                        key = self.graph.nodes[target].value
                        if label.startswith("key:") and type(key) is str and key.isidentifier():
                            fields[f"value:{label[4:]}"] = f"field:{key}"
                for label, target in record.references:
                    if record.kind == "function" and label.startswith("observed:"):
                        continue
                    if label != "weak_target" and target not in parents:
                        parents[target] = (node, fields.get(label, label))
                        pending.append(target)

        blockers = []
        for row in self.blockers.values():
            node = row["node"]
            path = []
            while node in parents:
                node, label = parents[node]
                path.append(label)
            blockers.append({**row, "path": path[::-1]})
        return {
            "passed": not blockers,
            "analysis": dict(self.analysis),
            "identity_edges": self.identity_edges,
            "target_sets": self.target_sets,
            "captured_python_functions": (
                None if self.graph is None else sum(node.kind == "function" for node in self.graph.nodes)
            ),
            "functions_checked": self.functions_checked,
            "startup_objects_checked": self.startup_objects_checked,
            "resource_snapshots": self.resource_snapshots,
            "cache_states": self.cache_states,
            "blocker_counts": dict(Counter(row["stage"] for row in blockers)),
            "lowering_opcode_counts": dict(Counter(row["opcode"] for row in blockers if "opcode" in row)),
            "blockers": blockers,
        }
