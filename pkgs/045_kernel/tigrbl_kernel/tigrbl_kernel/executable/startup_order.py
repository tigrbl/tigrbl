"""Order native startup relocations before rendering their C references."""

from collections import defaultdict
from heapq import heappop, heappush
import re


_REFERENCE = re.compile(r"@([0-9]+)@")


def pool_reference(slot):
    return f"@{slot}@"


def _allocation(slot, expression):
    return f"value = {expression}; if (!value) goto failed; PyTuple_SET_ITEM(pool, {slot}, value);"


def order_startup(constants, fills, constructors, *, resources=None, activate="", late=None):
    # Allocations publish identity. A constructor also needs its argument
    # containers populated before it can observe them.
    statements = []
    dependencies = []
    phases = []
    fill_actions = defaultdict(list)

    def add(statement, phase):
        index = len(statements)
        statements.append(statement)
        dependencies.append({int(slot) for slot in _REFERENCE.findall(statement)})
        phases.append(phase)
        return index

    for slot, expression in enumerate(constants):
        if slot in constructors:
            expression, _ = constructors[slot]
        add(_allocation(slot, expression), 2 if slot in constructors else 0)
    for slot, statement in fills:
        fill_actions[slot].append(add(statement, 1))
    for slot, (_, inputs) in constructors.items():
        for container in inputs:
            dependencies[slot].update(fill_actions[container])
    barrier = None
    if resources:
        # Exhaust ordinary allocations and fills first. Only relocations
        # which depend on a restored target run after resource activation.
        barrier = add(activate, 3)
        for target, owner in resources.items():
            dependencies[barrier].add(owner)
            dependencies[barrier].update(fill_actions[owner])
            dependencies[target].add(barrier)

    ready = []
    dependents = defaultdict(list)
    remaining = [len(inputs) for inputs in dependencies]
    for index, inputs in enumerate(dependencies):
        for prerequisite in inputs:
            dependents[prerequisite].append(index)
        if not inputs:
            heappush(ready, (phases[index], index))
    ordered = []
    activated = False
    while ready:
        _, index = heappop(ready)
        if activated and index < len(constants) and late is not None:
            late.add(index)
        if index == barrier:
            activated = True
        ordered.append(statements[index])
        for dependent in dependents[index]:
            remaining[dependent] -= 1
            if remaining[dependent] == 0:
                heappush(ready, (phases[dependent], dependent))
    if len(ordered) != len(statements):
        blocked = next(index for index, count in enumerate(remaining) if count)
        required = sorted(index for index in dependencies[blocked] if remaining[index])
        raise ValueError(f"native startup has a cycle at relocation {blocked}, waiting on {required}")
    return "\n".join(
        "    " + _REFERENCE.sub(r"PyTuple_GET_ITEM(pool, \1)", statement)
        for statement in ordered
    )
