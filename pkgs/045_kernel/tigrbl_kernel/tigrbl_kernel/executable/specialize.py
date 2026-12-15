"""Specialize direct builtin calls inside one basic block, without running code."""

import __future__
import builtins
from dataclasses import replace
import dis
import inspect
import sys
from types import CodeType

from .values import Names, UNKNOWN, string_product, string_substitution
from .ir import Reference, ReferenceKind
from .namespaces import captured_module, module_projection


_FUTURE_FLAGS = 0
for _feature in __future__.all_feature_names:
    _FUTURE_FLAGS |= getattr(__future__, _feature).compiler_flag


def generated_reads(graph, namespace, builtin_namespace, mutable, literals):
    """A specialized code unit can observe only the names it reads, absent reflection."""
    reads = {}
    for block in graph.blocks:
        for i, op in enumerate(block.instructions):
            if op.opcode != "LOAD_GLOBAL" or op.references[0].value not in {"eval", "exec"}:
                continue
            result = specialize(graph, op, block.instructions[i + 1:i + 16],
                                namespace, builtin_namespace, mutable, literals)
            if result and result[0].opcode == "STATIC_BODY":
                reads[op.offset] = result[0].references[0].value.co_names
            if result and result[0].opcode == "SELECT_BODY":
                _, choices = result[0].references[0].value
                reads[op.offset] = tuple(key for _, code in choices for key in code.co_names)
    return reads


def import_variants(tail, literals):
    """Evaluate pure string construction for each proven local selection.

    Keep the selector separate from the formatted module name. Refuse a
    second independent selector or conversion that might invoke user code.
    """
    selector = None
    variants = {None: []}
    for ins in tail:
        if ins.opcode == "LOAD_CONST":
            for stack in variants.values():
                stack.append(ins.references[0].value)
        elif ins.opcode in ("LOAD_FAST", "LOAD_FAST_CHECK"):
            value = literals.get(ins.offset)
            if type(value) is Names and selector is None:
                selector = ins.operand
                variants = {key: variants[None].copy() for key in sorted(value.values)}
            if type(value) is not str and (type(value) is not Names or ins.operand != selector):
                return
            for key, stack in variants.items():
                stack.append(key if type(value) is Names else value)
        elif ins.opcode == "FORMAT_SIMPLE":
            if not all(stack and type(stack[-1]) is str for stack in variants.values()):
                return
        elif ins.opcode in ("BUILD_STRING", "BINARY_OP"):
            if ins.opcode == "BINARY_OP" and ins.operand not in (0, 6):
                return
            count = 2 if ins.opcode == "BINARY_OP" else ins.operand
            for stack in variants.values():
                if not count or len(stack) < count or any(type(x) is not str for x in stack[-count:]):
                    return
                value = (string_substitution(*stack[-count:]) if ins.opcode == "BINARY_OP" and ins.operand == 6
                         else string_product(stack[-count:]))
                if value is UNKNOWN:
                    return
                stack[-count:] = [value]
        else:
            return
    if any(len(stack) != 1 or type(stack[0]) is not str for stack in variants.values()):
        return
    return selector, [(key, stack[0]) for key, stack in variants.items()]


def fromlist_projection(graph, tail, literals, namespace, builtin_namespace, mutable):
    """A module consumed only by getattr with a finite from-list key cannot escape."""
    i = next((j - 3 for j, op in enumerate(tail) if op.opcode == "CALL_KW"), -1)
    if i < 1:
        return
    parsed = import_variants(tail[:i], literals)
    if not parsed:
        return
    selector, variants = parsed
    arg = tail[i]
    # The next independent local ends module-name construction.
    if arg.opcode not in ("LOAD_FAST", "LOAD_FAST_CHECK"):
        return
    keys = literals.get(arg.offset)
    if type(keys) is not Names or len(tail) < i + 8:
        return
    build, kw, call, store, lookup, pair = tail[i + 1:i + 7]
    if (build.opcode not in ("BUILD_LIST", "BUILD_TUPLE") or build.operand != 1
            or kw.opcode != "LOAD_CONST" or kw.references[0].value != ("fromlist",)
            or call.opcode != "CALL_KW" or call.operand != 2 or store.opcode != "STORE_FAST"
            or lookup.opcode != "LOAD_GLOBAL" or not lookup.operand & 1
            or lookup.references[0].value != "getattr" or "getattr" in mutable
            or "getattr" in namespace or builtin_namespace.get("getattr") is not builtins.getattr
            or pair.opcode != "LOAD_FAST_LOAD_FAST" or pair.operand != (store.operand << 4 | arg.operand)
            or arg.operand > 15 or store.operand == arg.operand):
        return
    rest = tail[i + 7:]
    count = 3 if rest[0].opcode == "LOAD_CONST" else 2
    if len(rest) < count - 1 or rest[count - 2].opcode != "CALL" or rest[count - 2].operand != count:
        return
    alias = store.references[0].value
    if alias in graph.source.co_cellvars or {"locals", "vars", "exec", "eval"}.intersection(graph.source.co_names):
        return
    for block in graph.blocks:
        for ins in block.instructions:
            if ins is not pair and ins is not store and "FAST" in ins.opcode and any(
                    ref.value == alias for ref in ins.references):
                return
    projections = []
    for key, target in variants:
        module = captured_module(target)
        if (module is None or "__path__" in vars(module) or "__getattr__" in vars(module)
                or "__dict__" in keys.values or target.partition(".")[0] in sys.stdlib_module_names):
            return
        fields = tuple((k, vars(module)[k]) for k in sorted(keys.values) if k in vars(module))
        projections.append((key if key is not None else target, (module, fields)))
    return i + 4, (selector, tuple(projections))


def specialize(graph, op, tail, namespace, builtin_namespace, mutable, literals=None):
    if op.opcode != "LOAD_GLOBAL" or not op.operand & 1 or not tail:
        return None
    name = op.references[0].value
    if (name in mutable or name in namespace or builtin_namespace is None
            or name not in {"locals", "globals", "super", "eval", "exec", "compile", "__import__"}
            or builtin_namespace.get(name) is not vars(builtins)[name]):
        return None

    def fold(kind, count, value=None):
        return replace(op, opcode=kind, stack_delta=1,
                       references=(Reference(ReferenceKind.CONSTANT, value),)), count

    def known(ins):
        if ins.opcode == "LOAD_CONST":
            return ins.references[0].value
        return (literals or {}).get(ins.offset)

    if name == "__import__" and any(step.opcode == "CALL_KW" for step in tail):
        if (len(tail) >= 5 and tail[0].opcode == tail[1].opcode == "LOAD_CONST"
                and tail[2].opcode in ("BUILD_LIST", "BUILD_TUPLE") and tail[2].operand == 1
                and tail[3].opcode == "LOAD_CONST" and known(tail[3]) == ("fromlist",)
                and tail[4].opcode == "CALL_KW" and tail[4].operand == 2):
            target, field = known(tail[0]), known(tail[1])
            if (type(target) is str and target.isidentifier() and target not in sys.modules
                    and target not in sys.stdlib_module_names and type(field) is str and field.isidentifier()):
                return fold("CALL_IMPORT", 5, (target, (field,)))
        projected = fromlist_projection(graph, tail, literals or {}, namespace, builtin_namespace, mutable)
        if projected:
            return fold("SELECT_NAMESPACE", *projected)
    if (name == "__import__" and len(tail) >= 2 and tail[1].opcode == "CALL"
            and tail[1].operand == 1 and tail[0].opcode == "LOAD_CONST"):
        target = known(tail[0])
        if (type(target) is str and target.partition(".")[0] in sys.stdlib_module_names
                and all(part.isidentifier() for part in target.split("."))):
            return fold("HOST_IMPORT", 2, target)
        if type(target) is str and target not in sys.modules:
            if target.isidentifier():
                return fold("CALL_IMPORT", 2, (target, ()))
            parts = target.split(".")
            # __import__ returns the root. Require the entire dotted path
            # to be consumed before a projected parent can escape.
            if (len(parts) > 1 and len(tail) >= len(parts) + 1
                    and all(part.isidentifier() for part in parts)
                    and all(ins.opcode == "LOAD_ATTR" and not ins.operand & 1
                            and ins.references[0].value == part
                            for part, ins in zip(parts[1:], tail[2:]))):
                return fold("IMPORT_TREE", 2, target)
    if (name == "__import__" and len(tail) >= 3 and tail[1].opcode == "CALL"
            and tail[1].operand == 1):
        target = known(tail[0])
        options = sorted(target.values) if type(target) is Names else (target,)
        projections = []
        for name_option in options:
            if type(name_option) is not str or not name_option.isidentifier():
                return None
            module = captured_module(name_option)
            if module is None or name_option in sys.stdlib_module_names:
                return None
            consumer = tail[2]
            reads = generated_reads(graph, namespace, builtin_namespace, mutable, literals)
            symbols = module_projection(graph, module, consumer, reads)
            if consumer.opcode == "LOAD_ATTR":
                field = consumer.references[0].value
                if field in vars(module) and field != "__dict__":
                    symbols = module, ((field, vars(module)[field]),)
            if symbols is None:
                return None
            projections.append((name_option, symbols))
        return fold("SELECT_NAMESPACE", 2, (tail[0].operand, tuple(projections)))
    if tail[0].opcode == "CALL" and tail[0].operand == 0:
        if (name == "globals" and len(tail) >= 3 and tail[1].opcode == "LOAD_ATTR"
                and tail[1].references[0].value == "get" and tail[1].operand & 1
                and tail[2].opcode == "LOAD_CONST" and type(known(tail[2])) is str
                and not known(tail[2]).startswith("__")):
            return fold("GLOBAL_MAPPING", 1, known(tail[2]))
        if name == "globals" and len(tail) >= 3 and tail[2].opcode == "BINARY_SUBSCR":
            key = known(tail[1])
            if type(key) is str and key not in {"__builtins__", "__dict__"}:
                return fold("GLOBAL_ITEM", 3, key)
        if name == "locals" and graph.source.co_flags & inspect.CO_OPTIMIZED:
            return fold("FRAME_LOCALS", 1)
        if name == "super" and "__class__" in graph.source.co_freevars and graph.source.co_argcount:
            return fold("FRAME_SUPER", 1)
    if name in {"compile", "eval", "exec"} and graph.source.co_flags & inspect.CO_OPTIMIZED:
        nested = (name != "compile" and tail[0].opcode == "LOAD_GLOBAL" and tail[0].operand & 1
                  and tail[0].references[0].value == "compile" and "compile" not in mutable
                  and "compile" not in namespace and builtin_namespace.get("compile") is builtins.compile)
        args = tail[1:] if nested else tail
        mode, filename, count = name, "<string>", 2
        if nested or name == "compile":
            if (len(args) < 4 or args[3].opcode != "CALL" or args[3].operand != 3
                    or args[1].opcode != "LOAD_CONST" or args[2].opcode != "LOAD_CONST"):
                return None
            filename, mode = known(args[1]), known(args[2])
            if type(filename) is not str or mode not in ("exec", "eval") or nested and mode != name:
                return None
            count = 6 if nested else 4
        if name != "compile" and (len(tail) < count or tail[count-1].opcode != "CALL"
                                  or tail[count-1].operand != 1):
            return None
        if args[0].opcode not in ("LOAD_CONST", "LOAD_FAST", "LOAD_FAST_CHECK"):
            return None
        text = known(args[0])
        options = sorted(text.values) if type(text) is Names else (text,)
        bodies = []
        for source in options:
            if type(source) is not str or len(source) > 65536:
                return None
            try:
                raw = source.lstrip(" \t") if name == "eval" and not nested else source
                code = compile(raw, filename, mode,
                               flags=graph.source.co_flags & _FUTURE_FLAGS, dont_inherit=True)
            except (SyntaxError, ValueError, OverflowError, RecursionError):
                return None
            if any(type(item) is CodeType for item in code.co_consts):
                return None
            if name == "compile":
                return fold("CODE_METADATA", count, code) if len(options) == 1 else None
            for ins in dis.get_instructions(code):
                if ins.opname in {"LOAD_GLOBAL", "STORE_GLOBAL", "DELETE_GLOBAL", "IMPORT_NAME", "DELETE_NAME"}:
                    return None
                if ins.opname == "LOAD_NAME" and ins.argval in mutable:
                    return None
            bodies.append((source, code))
        if len(bodies) == 1:
            return fold("STATIC_BODY", count, bodies[0][1])
        if args[0].opcode in ("LOAD_FAST", "LOAD_FAST_CHECK"):
            return fold("SELECT_BODY", count, (args[0].operand, tuple(bodies)))
    return None
