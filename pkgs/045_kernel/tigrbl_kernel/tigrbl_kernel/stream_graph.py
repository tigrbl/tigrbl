"""Compile named streams to per-session transforms. Track IDs name mux inputs."""

from dataclasses import dataclass
from functools import partial
from graphlib import TopologicalSorter

from tigrbl_atoms.atoms.fragmentation import Fragments
from tigrbl_atoms.atoms.stream_pipeline import link_stage, link_buffer
from tigrbl_core._spec import BufferSpec, FragmentationSpec


class Buffered:
    def __init__(self, factory):
        self.buffer = factory()

    def feed(self, value):
        self.buffer.append(value, size=len(value))
        if hasattr(self.buffer, "popleft"):
            value = self.buffer.popleft()
        return (value,)

    def flush(self):
        return ()

    finish = flush

    def abort(self):
        self.buffer = None


@dataclass(frozen=True, slots=True)
class Node:
    name: str
    inputs: tuple
    encoder: object
    decoder: object


@dataclass(frozen=True, slots=True)
class StreamGraphPlan:
    nodes: tuple
    outputs: tuple

    def open(self, *, decode=False):
        return GraphSession(self, decode)


def link_graph(spec, **options):
    stages = {s.name: s for s in spec.stages}
    order = TopologicalSorter({s.name: s.inputs for s in spec.stages}).static_order()
    nodes = []
    types = {}
    used = set()
    for name in order:
        stage = stages[name]
        transform = stage.transform
        if isinstance(transform, FragmentationSpec):
            enc, dec = (
                partial(Fragments, transform, True),
                partial(Fragments, transform, False),
            )
            source = output = "bytes"
        elif isinstance(transform, BufferSpec):
            enc = dec = partial(Buffered, link_buffer(transform))
            source = output = "bytes"
        else:
            enc, dec, source, output = link_stage(transform, **options)
        if any(types[i] != source for i in stage.inputs):
            raise ValueError("incompatible graph input")
        tracks = getattr(transform, "tracks", ())
        if len(stage.inputs) > 1 or len(tracks) > 1:
            if {t.track_id for t in tracks} != set(stage.inputs):
                raise ValueError("mux inputs must match track IDs")
        nodes.append(Node(name, stage.inputs, enc, dec))
        types[name] = output
        used.update(stage.inputs)
    if set(stages) - used != set(spec.outputs):
        raise ValueError("outputs must be graph leaves")
    return StreamGraphPlan(tuple(nodes), spec.outputs)


class GraphSession:
    def __init__(self, plan, decode):
        self.decode = decode
        self.outputs = plan.outputs
        self.nodes = plan.nodes[::-1] if decode else plan.nodes
        self.roots = (
            plan.outputs
            if decode
            else tuple(n.name for n in self.nodes if not n.inputs)
        )
        self.steps = {}
        if decode:
            edges = [name for node in self.nodes for name in node.inputs]
            if len(edges) != len(set(edges)):
                raise ValueError("fan-out has no unique inverse")
        try:
            for node in self.nodes:
                self.steps[node.name] = (node.decoder if decode else node.encoder)()
        except Exception:
            self.abort()
            raise

    def feed(self, name, value):
        if name not in self.roots:
            raise ValueError("unknown graph input")
        return self._run({name: [value]})

    def flush(self):
        return self._run({}, "flush")

    def finish(self):
        return self._run({}, "finish")

    def _run(self, queues, action=None):
        if not self.steps:
            raise ValueError("graph closed")
        result = {}
        try:
            for node in self.nodes:
                step = self.steps[node.name]
                values = queues.get(node.name, [])
                if not self.decode:
                    for key in node.inputs:
                        values.extend(
                            (key, v) if len(node.inputs) > 1 else v for v in queues[key]
                        )
                out = [part for value in values for part in step.feed(value)]
                if action:
                    out.extend(getattr(step, action)())
                if self.decode and node.inputs:
                    if len(node.inputs) == 1:
                        queues[node.inputs[0]] = out
                    else:
                        for key, value in out:
                            if key not in node.inputs:
                                raise ValueError("unknown demux track")
                            queues.setdefault(key, []).append(value)
                else:
                    queues[node.name] = out
                    if out and (self.decode or node.name in self.outputs):
                        result[node.name] = out
            if action == "finish":
                self.steps.clear()
            return result
        except Exception:
            self.abort()
            raise

    def abort(self):
        while self.steps:
            self.steps.popitem()[1].abort()
