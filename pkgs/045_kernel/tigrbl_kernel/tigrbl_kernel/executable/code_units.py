"""CPython 3.13 code units. A nested body has no live function at export time."""

from dataclasses import dataclass, replace
import builtins
import inspect
import sys
from types import CodeType, FunctionType, ModuleType

from .namespaces import (
    absolute_name, captured_module, global_store, imported_alias, imported_symbols,
    module_projection, pending_children, retained_mapping,
)

from .flow import block_depths
from .specialize import generated_reads, specialize
from .ir import Reference, ReferenceKind


@dataclass(eq=False, slots=True)
class NestedBody:
    code: CodeType
    namespace: dict
    builtins: dict

    @property
    def __code__(self):
        return self.code

    @property
    def __globals__(self):
        return self.namespace

    @property
    def __builtins__(self):
        return self.builtins

    __defaults__ = __kwdefaults__ = None


def local_layout(code):
    """CPython localsplus shares argument slots with captured parameters."""
    return (*code.co_varnames, *(n for n in code.co_cellvars if n not in code.co_varnames),
            *code.co_freevars)


def lower_units(graph, namespace=None, builtin_namespace=None, mutable=(), literals=None, writes=None,
                *, complete_namespace=False):
    """Fold a straight-line function construction into one environment binding.

    Keep original offsets for diagnostics and never fold across an exception
    region or branch target. Attribute bits specify stack order, not values.
    """
    block_depths(graph)
    for block in graph.blocks:
        # dis already merged the high operand bits. Retain the block entry
        # for jumps and exception handlers, but ignore interior prefixes.
        instructions = [ins for j, ins in enumerate(block.instructions)
                        if not j or ins.opcode != "EXTENDED_ARG"]
        i = 0
        while i < len(instructions):
            op = instructions[i]
            i += 1
            if (complete_namespace and op.opcode in ("LOAD_GLOBAL", "LOAD_NAME")
                    and op.references[0].value == "globals" and builtin_namespace is not None
                    and builtin_namespace.get("globals") is builtins.globals):
                skip = int(op.opcode == "LOAD_NAME")
                if (i + skip < len(instructions)
                        and (instructions[i].opcode == "PUSH_NULL" if skip else op.operand & 1)
                        and instructions[i + skip].opcode == "CALL" and not instructions[i + skip].operand):
                    yield replace(op, opcode="MODULE_GLOBALS", stack_delta=1)
                    i += skip + 1
                    continue
            if op.opcode == "LOAD_GLOBAL" and namespace is not None:
                if (op.operand & 1 and op.references[0].value == "globals"
                        and "globals" not in namespace and builtin_namespace is not None
                        and builtin_namespace.get("globals") is builtins.globals
                        and global_store(instructions[i:])):
                    yield replace(op, opcode="GLOBAL_STORE_MAPPING", stack_delta=1)
                    i += 1
                    continue
                folded = specialize(graph, op, instructions[i:i + 15], namespace, builtin_namespace, mutable, literals)
                if folded:
                    operation, consumed = folded
                    yield operation
                    i += consumed
                    continue
                # A local may retain the live mapping and use computed keys.
                # Never give it a projection containing only literal reads.
                if (op.operand & 1 and op.references[0].value == "globals"
                        and "globals" not in namespace and builtin_namespace is not None
                        and builtin_namespace.get("globals") is builtins.globals
                        and retained_mapping(instructions[i:])):
                    owner = captured_module(namespace.get("__name__"))
                    if owner is not None and vars(owner) is namespace:
                        yield replace(op, opcode="CAPTURED_GLOBALS", stack_delta=1)
                        i += 1
                        continue
                if (op.operand & 1 and op.references[0].value == "locals"
                        and "locals" not in namespace and builtin_namespace is not None
                        and builtin_namespace.get("locals") is builtins.locals
                        and graph.source.co_flags & inspect.CO_OPTIMIZED and i < len(instructions)
                        and instructions[i].opcode == "CALL" and not instructions[i].operand):
                    yield replace(op, opcode="MUTABLE_LOCALS", stack_delta=1)
                    i += 1
                    continue
            if op.opcode == "IMPORT_NAME":
                args = instructions[i - 3:i - 1] if i >= 3 else ()
                if len(args) == 2 and args[0].opcode == args[1].opcode == "LOAD_CONST":
                    level, fields = (arg.references[0].value for arg in args)
                    name = op.references[0].value
                    absolute = absolute_name(namespace or {}, name, level)
                    if builtin_namespace is not None and builtin_namespace.get("__import__") is not builtins.__import__:
                        yield op
                        continue
                    if level == 0 and name.partition(".")[0] in sys.stdlib_module_names:
                        op = replace(op, opcode="IMPORT_ABSOLUTE")
                    elif absolute:
                        child = imported_alias(absolute, fields, instructions[i:i + 3], writes or {})
                        if child is not None:
                            reads = generated_reads(graph, namespace or {}, builtin_namespace, mutable, literals)
                            projection = module_projection(graph, child, instructions[i + 1], reads)
                            if projection is not None:
                                yield replace(op, opcode="IMPORT_CAPTURED", references=(
                                    Reference(ReferenceKind.NAME, child.__name__),
                                    Reference(ReferenceKind.CONSTANT, projection),
                                ))
                                yield instructions[i + 1]
                                i += 3
                                continue
                            if fields is None:
                                # The canonical child may have a different __name__
                                # from the spelling used by this package alias.
                                yield replace(op, opcode="IMPORT_OBJECT", references=(
                                    Reference(ReferenceKind.CONSTANT, child),
                                ))
                                yield instructions[i + 1]
                                i += 3
                                continue
                        symbols = imported_symbols(namespace or {}, name, level, fields)
                        if fields is None and "." not in absolute and i < len(instructions):
                            module = captured_module(absolute)
                            if module is not None:
                                reads = generated_reads(graph, namespace or {}, builtin_namespace, mutable, literals)
                                symbols = module_projection(graph, module, instructions[i], reads)
                                if symbols is None:
                                    yield replace(op, opcode="IMPORT_OBJECT", references=(
                                        Reference(ReferenceKind.CONSTANT, module),
                                    ))
                                    continue
                        if symbols is not None:
                            owner, entries = symbols
                            # An explicit from-list gives the lazy attribute
                            # hook a literal argument. Keep the lookup and
                            # exceptions at the original IMPORT_FROM offset.
                            if (fields and "*" not in fields and "__getattr__" not in fields
                                    and "__getattr__" not in (writes or {}).get(id(vars(owner)), ())
                                    and any(k == "__getattr__" and type(v) is FunctionType
                                            and v.__code__.co_argcount for k, v in entries)):
                                hook = vars(owner)["__getattr__"]
                                tail = instructions[i:i + 2 * len(fields)]
                                if len(tail) == 2 * len(fields) and all(
                                        read.opcode == "IMPORT_FROM" and read.references[0].value == key
                                        and store.opcode in {"STORE_FAST", "STORE_NAME", "STORE_DEREF"}
                                        for key, read, store in zip(fields, tail[::2], tail[1::2])):
                                    symbols = owner, tuple(pair for pair in entries if pair[0] != "__getattr__")
                                    for j, key in enumerate(fields):
                                        if key not in vars(owner):
                                            read = instructions[i + 2 * j]
                                            instructions[i + 2 * j] = replace(
                                                read, opcode="IMPORT_LAZY_MEMBER",
                                                references=(*read.references, Reference(ReferenceKind.CONSTANT, hook)),
                                            )
                            op = replace(op, opcode="IMPORT_CAPTURED", references=(
                                Reference(ReferenceKind.NAME, absolute),
                                Reference(ReferenceKind.CONSTANT, symbols),
                            ))
                        elif children := pending_children(captured_module(absolute), fields):
                            package = captured_module(absolute)
                            existing = tuple((key, vars(package)[key]) for key in fields if key in vars(package))
                            op = replace(op, opcode="IMPORT_CHILDREN", references=(
                                Reference(ReferenceKind.NAME, absolute),
                                Reference(ReferenceKind.CONSTANT, (package, existing, children)),
                            ))
                        elif absolute not in sys.modules and fields is None and "." in absolute:
                            op = replace(op, opcode="IMPORT_DOTTED", references=(
                                Reference(ReferenceKind.CONSTANT, absolute),
                            ))
                        elif absolute not in sys.modules and (fields or "." not in absolute):
                            op = replace(op, opcode="IMPORT_DEFERRED", references=(
                                Reference(ReferenceKind.NAME, absolute),
                                Reference(ReferenceKind.CONSTANT, fields),
                            ))
            if (op.opcode == "LOAD_GLOBAL" and not op.operand & 1 and namespace is not None
                    and op.references[0].value not in mutable
                    and i < len(instructions) and instructions[i].opcode == "LOAD_ATTR"):
                owner = namespace.get(op.references[0].value)
                attr = instructions[i]
                key = attr.references[0].value
                if (type(owner) is ModuleType and key in vars(owner)
                        and vars(owner).get("__name__", "").partition(".")[0] not in sys.stdlib_module_names):
                    # Walk direct module re-exports only while the parent
                    # binding cannot change. Leave the last read dynamic
                    # when another body can write that leaf.
                    delta = op.stack_delta + attr.stack_delta
                    while (writes is not None and not attr.operand & 1
                           and key not in writes.get(id(vars(owner)), ())
                           and i + 1 < len(instructions) and instructions[i + 1].opcode == "LOAD_ATTR"):
                        child = vars(owner)[key]
                        field = instructions[i + 1].references[0].value
                        if (type(child) is not ModuleType or field not in vars(child)
                                or field == "__dict__"
                                or vars(child).get("__name__", "").partition(".")[0] in sys.stdlib_module_names):
                            break
                        i += 1
                        owner, key, attr = child, field, instructions[i]
                        delta += attr.stack_delta
                    yield replace(op, opcode="LOAD_LINKED_ATTRIBUTE", operand=attr.operand,
                                  stack_delta=delta,
                                  references=(Reference(ReferenceKind.CONSTANT, (owner, key, vars(owner)[key])),))
                    i += 1
                    continue
            # Prove a frame-sensitive builtin is consumed by an explicit
            # call before allowing it to escape into the host interpreter.
            if op.opcode == "LOAD_GLOBAL" and op.references[0].value in {"vars", "super"}:
                tail = instructions[i:i + 3]
                simple = {"LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_DEREF", "LOAD_CONST"}
                if (op.operand & 1 and len(tail) >= 2 and tail[0].opcode in simple
                        and tail[1].opcode == "CALL" and tail[1].operand == 1):
                    op = replace(op, opcode="LOAD_EXPLICIT_BUILTIN")
                elif (not op.operand & 1 and len(tail) == 3
                      and all(x.opcode in simple or (x.opcode == "LOAD_GLOBAL" and not x.operand & 1)
                              for x in tail[:2])
                      and tail[2].opcode == "LOAD_SUPER_ATTR" and op.references[0].value == "super"):
                    op = replace(op, opcode="LOAD_EXPLICIT_BUILTIN")
                elif (not op.operand & 1 and len(tail) >= 2 and tail[0].opcode == "LOAD_FAST_LOAD_FAST"
                      and tail[1].opcode == "LOAD_SUPER_ATTR" and op.references[0].value == "super"):
                    op = replace(op, opcode="LOAD_EXPLICIT_BUILTIN")
            if (op.opcode == "LOAD_CONST" and type(op.references[0].value) is CodeType
                    and i < len(instructions) and instructions[i].opcode == "MAKE_FUNCTION"):
                end = i + 1
                attributes = []
                while end < len(instructions) and instructions[end].opcode == "SET_FUNCTION_ATTRIBUTE":
                    attributes.append(instructions[end].operand)
                    end += 1
                if all(key in (1, 2, 4, 8) for key in attributes) and len(set(attributes)) == len(attributes):
                    yield replace(op, opcode="BIND_FUNCTION", stack_delta=1 - len(attributes),
                                  references=(*op.references, Reference(ReferenceKind.CONSTANT, tuple(attributes))))
                    i = end
                    continue
            yield op
