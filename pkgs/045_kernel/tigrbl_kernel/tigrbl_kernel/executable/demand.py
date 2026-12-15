"""Keep callable identity, possible execution and startup provenance separate."""

from collections import defaultdict, deque


class BodyDemand:
    def __init__(self):
        self.ready = deque()
        self.scheduled = set()
        self.retained = set()
        self.pending = set()
        self.edges = defaultdict(dict)
        self.origin = (None, None)
        self.pool = {}
        self.live = {}
        self.witnesses = set()

    def propagate(self, flow, symbols):
        # Promote retained bodies only at live call sites. A candidate path is
        # evidence of a possible call, never authority to erase alternatives.
        for edge in sorted(flow.edges):
            if edge in self.witnesses:
                continue
            owner, offset, target, reason = edge
            parent = symbols.get(flow.nodes[owner].value)
            child = symbols.get(flow.nodes[target].value)
            if child is None or offset not in self.live.get(parent, ()):
                continue
            self.witnesses.add(edge)
            self.origin = parent, offset
            self.require(child, reason)

    def report_flow(self, flow, diagnostics, names):
        diagnostics.analysis.update({
            "object_contexts": len(flow.inputs),
            "object_visits": flow.visits,
            "object_writes": sum(flow.heap.versions.values()),
            "allocation_sites": len(flow.heap.sites),
            "identity_edges": len(self.witnesses),
        })
        diagnostics.identity_edges = sorted((
            {"caller": names(flow.nodes[owner].value), "offset": offset,
             "target": names(flow.nodes[target].value), "kind": reason}
            for owner, offset, target, reason in self.witnesses
        ), key=lambda row: (row["caller"], row["offset"], row["target"], row["kind"]))


    def require(self, symbol, reason):
        parent, offset = self.origin
        self.edges[parent][symbol, reason, offset] = None
        if symbol not in self.scheduled:
            self.scheduled.add(symbol)
            self.ready.append(symbol)
        self.pending.discard(symbol)

    def retain(self, symbol):
        self.retained.add(symbol)
        parent, offset = self.origin
        self.edges[parent][symbol, "retained reference", offset] = None
        if symbol not in self.scheduled:
            self.pending.add(symbol)

    def close_frontier(self):
        # A callable that can escape through an opaque object, descriptor or
        # callback still needs a real body. Never substitute a throwing stub.
        if not self.ready and self.pending:
            self.ready.extend(sorted(self.pending))
            self.scheduled.update(self.pending)
            self.pending.clear()

    def explain(self, diagnostics, names):
        # Prefer paths without speculative edges, even over shorter paths
        # through a retained object. Keep bytecode offsets for each demand.
        parents = {}
        for conservative in (False, True):
            queue = deque([None, *parents])
            while queue:
                parent = queue.popleft()
                for symbol, reason, offset in self.edges.get(parent, ()):
                    if symbol in parents:
                        continue
                    if not conservative and reason not in ("entry", "call", "initializer", "generated call", "property",
                                                          "bound call", "constructor", "callable object", "finite call"):
                        continue
                    parents[symbol] = parent, reason, offset
                    queue.append(symbol)
            if not conservative:
                direct = set(parents)
        diagnostics.analysis.update({
            "retained_callable_slots": len(self.retained),
            "execution_chain_bodies": len(direct),
            "conservative_bodies": len(self.scheduled - direct),
        })
        for key, symbols in diagnostics.lowering_symbols.items():
            paths = []
            for symbol in sorted(symbols):
                steps = []
                node = symbol
                while node in parents:
                    parent, reason, offset = parents[node]
                    steps.append(dict(body=names[node], reason=reason, offset=offset))
                    node = parent
                paths.append(dict(conservative=symbol not in direct, steps=steps[::-1]))
            diagnostics.blockers[key]["demand"] = paths
