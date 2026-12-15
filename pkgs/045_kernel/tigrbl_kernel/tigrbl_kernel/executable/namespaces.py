"""Resolve imports from existing module dictionaries without running import hooks."""

from importlib.util import resolve_name
import builtins
import dis
import sys
from types import CodeType, FunctionType, ModuleType


def absolute_name(namespace, name, level):
    if type(level) is not int or level < 0:
        return None
    if level == 0:
        return name
    package = namespace.get("__package__")
    if package is None:
        module = namespace.get("__name__")
        if type(module) is not str:
            return None
        package = module if "__path__" in namespace else module.rpartition(".")[0]
    if type(package) is not str or not package or level > len(package.split(".")):
        return None
    try:
        return resolve_name("." * level + name, package)
    except ImportError:
        return None


def captured_module(name):
    module = sys.modules.get(name)
    if type(module) is ModuleType:
        canonical = vars(module).get("__name__")
        if type(canonical) is str and sys.modules.get(canonical) is module:
            return module
    return None


def imported_symbols(namespace, name, level, names):
    """Capture explicit, existing from-imports. Never invoke module __getattr__."""
    absolute = absolute_name(namespace, name, level)
    if not absolute or type(names) is not tuple or not names:
        return None
    module = captured_module(absolute)
    if module is None:
        return None
    fields = vars(module)
    if names == ("*",):
        exports = fields.get("__all__")
        if exports is None and "__all__" not in fields and "__getattr__" not in fields:
            names = tuple(k for k in fields if type(k) is str and not k.startswith("_"))
        elif type(exports) in (tuple, list) and all(type(k) is str for k in exports):
            names = (*exports, "__all__")
        else:
            return None
    if not all(type(key) is str and key.isidentifier() for key in names):
        return None
    if not all(key in fields for key in names):
        # A plain module can implement PEP 562. Link the actual hook and
        # let IMPORT_FROM invoke it at the original site, never at export.
        # A package also needs implicit child-import resolution.
        if "__path__" in fields:
            return None
        names = tuple(key for key in names if key in fields)
        if "__getattr__" in fields:
            if type(fields["__getattr__"]) is not FunctionType:
                return None
            names += ("__getattr__",)
    return module, tuple((key, fields[key]) for key in names)


def pending_children(module, fields):
    """An existing package can still require importing from-list children."""
    if module is None or type(fields) is not tuple or not fields:
        return ()
    ns = vars(module)
    if "__path__" not in ns or "__getattr__" in ns:
        return ()
    if not all(type(key) is str and key.isidentifier() for key in fields):
        return ()
    children = tuple(key for key in fields if key not in ns)
    if any(module.__name__ + "." + key in sys.modules for key in children):
        return ()
    return children


def imported_alias(absolute, fields, tail, writes):
    """Resolve the child in import a.b as c or from a import b as c."""
    if (len(tail) != 3 or [ins.opcode for ins in tail] != ["IMPORT_FROM", "STORE_FAST", "POP_TOP"]):
        return None
    key = tail[0].references[0].value
    if fields is None:
        parent, _, leaf = absolute.partition(".")
        if leaf != key:
            return None
    elif fields == (key,):
        parent = absolute
    else:
        return None
    package = captured_module(parent)
    if package is None or key in writes.get(id(vars(package)), ()):
        return None
    child = captured_module(parent + "." + key)
    if child is not None and vars(package).get(key) is child:
        return child
    return None


def initializer_projection(code, module, alias):
    """Collect direct module reads across a source unit and its nested code."""
    if code.co_name != "<module>":
        return None
    pending = [code]
    fields = {}
    for body in pending:
        pending.extend(x for x in body.co_consts if type(x) is CodeType)
        ops = [op for op in dis.get_instructions(body) if op.opname != "EXTENDED_ARG"]
        for i, op in enumerate(ops):
            if op.opname not in {"LOAD_NAME", "LOAD_GLOBAL", "LOAD_FROM_DICT_OR_GLOBALS"}:
                continue
            if op.argval in {"globals", "vars", "exec", "eval", "locals"}:
                return None
            if op.argval != alias:
                continue
            if i + 1 == len(ops) or ops[i + 1].opname != "LOAD_ATTR" or ops[i + 1].is_jump_target:
                return None
            key = ops[i + 1].argval
            if key == "__dict__" or key not in vars(module):
                return None
            fields[key] = vars(module)[key]
    return module, tuple(fields.items())


def module_projection(graph, module, store, generated=None):
    """Only project nonescaping aliases whose every read is a named lookup."""
    if store.opcode == "STORE_NAME":
        return initializer_projection(graph.source, module, store.references[0].value)
    if store.opcode != "STORE_FAST":
        return None
    alias = store.references[0].value
    if alias in graph.source.co_cellvars:
        return None
    fields = {}
    for block in graph.blocks:
        for index, ins in enumerate(block.instructions):
            if ins is store:
                continue
            if ins.opcode == "LOAD_GLOBAL" and ins.references[0].value in {"locals", "vars", "eval", "exec"}:
                reads = (generated or {}).get(ins.offset)
                if reads is None or alias in reads or {"locals", "vars", "eval", "exec"}.intersection(reads):
                    return None
            if "FAST" not in ins.opcode or all(ref.value != alias for ref in ins.references):
                continue
            # CPython 3.13 pairs two local loads. Only the last result
            # reaches the immediately following attribute lookup.
            if ins.opcode == "LOAD_FAST_LOAD_FAST":
                if ins.references[0].value == alias or ins.references[1].value != alias:
                    return None
            elif ins.opcode not in ("LOAD_FAST", "LOAD_FAST_CHECK"):
                return None
            if index + 1 >= len(block.instructions):
                return None
            attr = block.instructions[index + 1]
            if attr.opcode != "LOAD_ATTR":
                return None
            key = attr.references[0].value
            if key not in vars(module) or key == "__dict__":
                return None
            fields[key] = vars(module)[key]
    return module, tuple(fields.items())


class GlobalWrites(set):
    """Membership means a name may be rebound, including by a computed key."""
    dynamic = False

    def __contains__(self, key):
        return self.dynamic or super().__contains__(key)


def global_store(tail):
    """Only accept stack shapes where the globals dictionary cannot escape."""
    if len(tail) < 3 or tail[0].opcode != "CALL" or tail[0].operand:
        return False
    depth = 0
    for op in tail[1:]:
        if op.opcode == "STORE_SUBSCR":
            return depth == 1
        if op.opcode in ("LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_DEREF", "LOAD_CONST"):
            depth += 1
        elif op.opcode == "LOAD_ATTR" and depth and not op.operand & 1:
            continue
        elif op.opcode == "BINARY_OP" and depth >= 2:
            depth -= 1
        else:
            return False
    return False


def retained_mapping(tail):
    """The live dictionary is retained locally or passed as a call argument."""
    if len(tail) < 2 or tail[0].opcode != "CALL" or tail[0].operand:
        return False
    if tail[1].opcode in ("STORE_FAST", "STORE_FAST_LOAD_FAST"):
        return True
    # A partial stack match is sufficient here. The entire namespace is
    # linked and all its names are invalidated, even if the callee mutates it.
    for op in tail[1:]:
        if op.opcode in ("CALL", "CALL_KW"):
            return True
        if op.opcode not in ("LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_ATTR", "LOAD_GLOBAL",
                             "LOAD_CONST", "LOAD_DEREF", "PUSH_NULL"):
            return False
    return False


def mutable_namespaces(graph):
    """Map each globals dictionary to the names written by any captured body."""
    writes = {}
    code_graphs = {id(node.value): node.code for node in graph.nodes if node.code is not None}
    seen = set()
    for node in graph.nodes:
        if node.kind != "function":
            continue
        owner = id(node.value.__globals__)
        pending = [node.value.__code__]
        while pending:
            code = pending.pop()
            key = owner, id(code)
            if key in seen:
                continue
            seen.add(key)
            pending.extend(item for item in code.co_consts if type(item) is CodeType)
            for block in code_graphs[id(code)].blocks:
                ops = block.instructions
                for i, op in enumerate(ops):
                    if op.opcode in ("STORE_GLOBAL", "DELETE_GLOBAL"):
                        writes.setdefault(owner, GlobalWrites()).add(op.references[0].value)
                    elif (op.opcode == "LOAD_GLOBAL" and op.operand & 1 and op.references[0].value == "globals"
                          and "globals" not in node.value.__globals__
                          and node.value.__builtins__.get("globals") is builtins.globals):
                        tail = [item for item in ops[i + 1:] if item.opcode != "EXTENDED_ARG"]
                        if (not global_store(tail) and retained_mapping(tail)
                                and not (tail[1].opcode == "LOAD_ATTR" and tail[1].operand & 1
                                         and tail[1].references[0].value == "get"
                                         and len(tail) >= 3 and tail[2].opcode == "LOAD_CONST")):
                            writes.setdefault(owner, GlobalWrites()).dynamic = True
                        if global_store(tail):
                            names = writes.setdefault(owner, GlobalWrites())
                            if tail[1].opcode == "LOAD_CONST" and tail[2].opcode == "STORE_SUBSCR" and type(tail[1].references[0].value) is str:
                                names.add(tail[1].references[0].value)
                            else:
                                names.dynamic = True
    return writes
