"""Find all aliases capable of exposing a captured container at runtime."""

from collections import defaultdict
from types import CodeType, ModuleType

from .namespaces import mutable_namespaces


class OpenUse(Exception):
    """Analysis could not close every use. Retain the original object."""


REFLECTION = frozenset({
    "globals", "locals", "vars", "eval", "exec", "__globals__", "__closure__",
    "cell_contents", "_getframe", "currentframe", "f_globals", "f_locals",
})


class EscapeIndex:
    def __init__(self, graph, candidates):
        self.graph = graph
        self.roots = set(graph.roots.values())
        self.incoming = defaultdict(list)
        self.visible = set()
        self.weak = {child for node in graph.nodes if node.kind == "weakref"
                     for label, child in node.references if label == "weak_target"}
        self.writes = mutable_namespaces(graph)
        self.dynamic = set()
        nodes = graph.nodes
        tracked = set(candidates)
        tracked.update(i for i, n in enumerate(nodes) if n.kind in {"cell", "tuple"})
        for i, node in enumerate(nodes):
            if type(node.value) is ModuleType:
                self.visible.add(id(vars(node.value)))
            if node.kind == "function":
                fn = node.value
                if REFLECTION.intersection(fn.__code__.co_names):
                    self.dynamic.add(id(fn.__globals__))
            for label, child in node.references:
                if child in tracked and not (node.kind == "function" and label.startswith("observed:")):
                    self.incoming[child].append((i, label))
        for _, _, _, carrier in graph.weak_bindings:
            self.roots.add(carrier)

    def owners(self, index):
        if index in self.roots or not self.incoming[index]:
            raise OpenUse("external or untracked owner")
        return self.incoming[index]

    def readers(self, index):
        nodes = self.graph.nodes
        if any(target in self.weak for _, target in nodes[index].references):
            raise OpenUse("weakly observed target")
        consumers = set()
        cells = set()
        for owner, label in self.owners(index):
            source = nodes[owner]
            if source.kind == "function" and label.startswith("global:"):
                fn = source.value
                namespace = id(fn.__globals__)
                if (namespace in self.visible or namespace in self.dynamic
                        or label[7:] in self.writes.get(namespace, ())):
                    raise OpenUse("mutable or observable global")
                consumers.add(fn)
            elif source.kind == "cell" and label == "contents":
                cells.add(id(source.value))
                for parent, position in self.owners(owner):
                    if nodes[parent].kind != "tuple" or not position.isdigit():
                        raise OpenUse("cell alias")
                    for user, edge in self.owners(parent):
                        if nodes[user].kind != "function" or edge != "closure":
                            raise OpenUse("exposed closure")
                        consumers.add(nodes[user].value)
            else:
                raise OpenUse("shared storage")
        for fn in consumers:
            if (REFLECTION.intersection(fn.__code__.co_names)
                    or any(type(c) is CodeType for c in fn.__code__.co_consts)):
                raise OpenUse("reflection or nested capture")
        return consumers, cells
