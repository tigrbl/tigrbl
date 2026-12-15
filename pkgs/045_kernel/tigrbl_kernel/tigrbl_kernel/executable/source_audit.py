"""Assess source-based backend feasibility without executing module top levels."""

from collections import Counter, defaultdict
from pathlib import Path
from types import CodeType


def _nested(module):
    pending = [module]
    while pending:
        for item in pending.pop().co_consts:
            if type(item) is CodeType:
                yield item
                pending.append(item)


def source_coverage(program):
    """Compare captured bodies with locally compiled files, never import them.

    A match is evidence of source availability only. Function environments,
    defaults, decorators and module initialization still need separate linking.
    """
    files = defaultdict(list)
    verdicts = {}
    for unit in program.units:
        code = program.graph.nodes[unit.node].value
        files[code.co_filename].append((unit.node, code))
    for filename, entries in files.items():
        path = Path(filename)
        try:
            if filename.startswith("<") or path.suffix not in (".py", ".pyw") or not path.is_file():
                status = "no_source_file"
            else:
                module = compile(path.read_bytes(), filename, "exec", dont_inherit=True)
                by_location = defaultdict(list)
                for code in _nested(module):
                    by_location[code.co_qualname, code.co_firstlineno].append(code)
                for node, code in entries:
                    candidates = by_location[code.co_qualname, code.co_firstlineno]
                    verdicts[node] = "matched" if code in candidates else "different_code"
                continue
        except (OSError, SyntaxError, ValueError, OverflowError, RecursionError):
            status = "source_unavailable"
        for node, _ in entries:
            verdicts[node] = status
    return {
        "code_objects": dict(Counter(verdicts.values())),
        "functions": dict(Counter(
            verdicts[unit.node] for unit in program.units for _ in unit.functions
        )),
        "unmatched_nodes": {str(i): status for i, status in verdicts.items() if status != "matched"},
    }
