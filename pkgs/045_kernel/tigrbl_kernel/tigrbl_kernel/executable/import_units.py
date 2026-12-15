"""Build-time discovery of source modules that have not run yet."""

from dataclasses import dataclass
import dis
from importlib.machinery import BuiltinImporter, ExtensionFileLoader, FrozenImporter, PathFinder, SourceFileLoader
from pathlib import Path
import sys
from types import CodeType

from .namespaces import GlobalWrites, captured_module, imported_symbols
from .native_diagnostics import UnsupportedNativeCode


@dataclass
class ImportUnit:
    code: CodeType
    namespace: dict
    bodies: dict
    writes: GlobalWrites
    search_path: tuple | None


class MissingModule(UnsupportedNativeCode):
    """A negative result from the standard, closed import environment."""


class ExtensionUnit(Exception):
    """A binary module must be linked from its ELF, never compiled as Python."""


def read_unit(name, units):
    """Read an ordinary .py file without importing it or writing a pyc."""
    if name in sys.modules or not all(part.isidentifier() for part in name.split(".")):
        raise UnsupportedNativeCode(f"import {name!r} needs a linked namespace")
    parent = name.rpartition(".")[0]
    path = None
    if parent:
        module = captured_module(parent)
        path = vars(module).get("__path__") if module else (
            units[parent].search_path if parent in units else None)
        if type(path) not in (list, tuple) and type(path).__name__ == "_NamespacePath" and type(path).__module__ == "_frozen_importlib_external":
            path = tuple(path)
        if type(path) not in (list, tuple):
            raise UnsupportedNativeCode(f"import {name!r} requires package initialization for {parent!r}")
    try:
        spec = PathFinder.find_spec(name, path)
        if spec is None:
            if (all(finder is BuiltinImporter or finder is FrozenImporter or finder is PathFinder
                    for finder in sys.meta_path)
                    and not BuiltinImporter.find_spec(name) and not FrozenImporter.find_spec(name)):
                raise MissingModule(name)
            raise UnsupportedNativeCode(f"import {name!r} has no resolved module in the build environment")
        if type(spec.loader) is ExtensionFileLoader and spec.submodule_search_locations is None:
            raise ExtensionUnit(spec.origin)
        if type(spec.loader) is not SourceFileLoader:
            raise UnsupportedNativeCode(f"import {name!r} requires a custom loader")
        code = compile(Path(spec.origin).read_bytes(), spec.origin, "exec", dont_inherit=True)
    except UnsupportedNativeCode:
        raise
    except (OSError, SyntaxError, ImportError, ValueError) as exc:
        raise UnsupportedNativeCode(f"cannot lower import {name!r}: {exc}") from exc
    search_path = None if spec.submodule_search_locations is None else tuple(spec.submodule_search_locations)
    namespace = {"__name__": name, "__package__": spec.parent, "__file__": spec.origin}
    bodies = {id(code): code}
    writes = GlobalWrites()
    pending = [code]
    for body in pending:
        for const in body.co_consts:
            if type(const) is CodeType:
                bodies[id(const)] = const
                pending.append(const)
        instructions = list(dis.get_instructions(body))
        for i, ins in enumerate(instructions):
            if ins.opname == "IMPORT_STAR" or (ins.opname == "CALL_INTRINSIC_1" and ins.argrepr == "INTRINSIC_IMPORT_STAR"):
                symbols = None
                if (i >= 3 and instructions[i - 1].opname == "IMPORT_NAME"
                        and instructions[i - 2].argval == ("*",)):
                    symbols = imported_symbols(namespace, instructions[i - 1].argval,
                                               instructions[i - 3].argval, ("*",))
                if symbols is None:
                    # Deferred initializers can synthesize __all__. Their
                    # exports become known at the import site, and can even
                    # replace a builtin previously used in this module.
                    writes.dynamic = True
                else:
                    writes.update(key for key, _ in symbols[1] if key != "__all__")
            if ins.opname in ("STORE_GLOBAL", "DELETE_GLOBAL") or (
                    body is code and ins.opname in ("STORE_NAME", "DELETE_NAME")):
                writes.add(ins.argval)
            if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME") and ins.argval in {
                "__spec__", "__loader__", "__cached__", "__builtins__", "__path__",
            }:
                raise UnsupportedNativeCode(f"import {name!r} observes loader state {ins.argval!r}")
    return ImportUnit(code, namespace, bodies, writes, search_path)
