"""Finite paths from a value to an observed receiver, without invoking Python hooks."""

from dataclasses import dataclass


class Escape(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Paths:
    routes: frozenset

    def __post_init__(self):
        if len(self.routes) > 128 or any(len(path) > 24 for path in self.routes):
            raise Escape("unbounded receiver paths")

    def under(self, kind, key):
        return Paths(frozenset(((kind, key), *path) for path in self.routes))

    def read(self, kind, key):
        paths = set()
        for path in self.routes:
            if not path or path[0][0] != kind:
                raise Escape("ambiguous container access")
            if path[0][1] == key:
                paths.add(path[1:])
        return Paths(frozenset(paths)) if paths else None


RECEIVER = Paths(frozenset({()}))


def tracked(value):
    return type(value) is Paths


def direct(value):
    return tracked(value) and value == RECEIVER


def union(left, right):
    if not tracked(left):
        return right if tracked(right) else None
    if not tracked(right):
        return left
    return Paths(left.routes | right.routes)


def join_into(state, name, value):
    if not tracked(value):
        return False
    previous = state.get(name)
    updated = union(previous, value)
    if updated == previous:
        return False
    state[name] = updated
    return True


def pack(pairs, *, sequence=False):
    result = None
    for key, value in pairs:
        if tracked(key):
            raise Escape("receiver used as a map key")
        if tracked(value):
            if type(key) not in (int, str):
                raise Escape("unknown container key")
            result = union(result, value.under("index" if sequence else "key", key))
    return result


def subscript(container, key):
    if tracked(key) or direct(container):
        raise Escape("receiver used in subscription")
    if not tracked(container):
        return None
    if type(key) not in (int, str):
        raise Escape("dynamic container index")
    kinds = {path[0][0] for path in container.routes if path}
    if kinds == {"index"}:
        if type(key) is not int or key < 0:
            raise Escape("unknown sequence position")
        return container.read("index", key)
    return container.read("key", key)


class ObjectHeap:
    """Captured object identities plus monotone field updates for allocation sites."""

    def __init__(self, nodes, state):
        from collections import defaultdict

        self.nodes = nodes
        self.state = state
        self.objects = {}
        self.sites = {}
        self.classes = {}
        self.fields = defaultdict(frozenset)
        self.readers = defaultdict(set)
        self.versions = defaultdict(int)

    def ref(self, value):
        self.objects[id(value)] = value
        return frozenset((id(value),))

    def value(self, obj):
        node = self.nodes.get(obj)
        return node.value if node else self.objects.get(obj)

    def allocate(self, function, offset, cls):
        site = function, offset, id(cls)
        obj = self.sites.setdefault(site, -len(self.sites) - 1)
        self.classes[obj] = cls
        return obj

    @staticmethod
    def lookup(cls, name):
        for base in type.__dict__["__mro__"].__get__(cls):
            fields = type.__dict__["__dict__"].__get__(base)
            if name in fields:
                return fields[name]
        return None

    def layout(self, obj):
        cls = self.classes.get(obj, type(self.value(obj)))
        if self.lookup(cls, "__getattribute__") is object.__getattribute__:
            return cls
        return None

    def read(self, obj, name, reader):
        key = obj, name
        self.readers[key].add(reader)
        result = self.fields[key]
        node = self.nodes.get(obj)
        if node and node.kind == "instance":
            for label, index in node.references:
                if label == "dict":
                    state = self.state[index].value
                    if type(state) is dict:
                        for field, value in state.items():
                            if type(field) is str and field == name:
                                result |= self.ref(value)
                                break
        return result

    def items(self, objects, keys, reader):
        """Read built-in containers without invoking user equality, hash or lookup."""
        result = frozenset()
        for obj in objects:
            container = self.value(obj)
            if type(container) not in (dict, list, tuple):
                continue
            for identity in keys:
                key = self.value(identity)
                if type(key) not in (str, int):
                    continue
                location = obj, ("item", key)
                self.readers[location].add(reader)
                result |= self.fields[location]
                if type(container) is dict:
                    for candidate, value in container.items():
                        if type(candidate) is type(key) and candidate == key:
                            result |= self.ref(value)
                            break
                elif type(key) is int and -len(container) <= key < len(container):
                    result |= self.ref(container[key])
        return result

    def write(self, obj, name, values):
        key = obj, name
        if values <= self.fields[key]:
            return ()
        self.fields[key] |= values
        self.versions[key] += 1
        return self.readers[key]
