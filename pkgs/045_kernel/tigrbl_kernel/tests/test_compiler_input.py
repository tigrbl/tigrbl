from dataclasses import replace
import sys
import json

import pytest

from tigrbl_kernel.executable.compiler import inventory, prepare
from tigrbl_kernel.executable.flow import block_depths
from tigrbl_kernel.executable.lower import lower_code
from tigrbl_kernel.executable.graph import _capture, ExecutableGraph
from tigrbl_kernel.executable.report import write_discovery_report
from tigrbl_kernel.executable.source_audit import source_coverage
from tigrbl_kernel.models import KernelPlan


def capture(**roots):
    ids, nodes = _capture(roots, 10000)
    return ExecutableGraph(KernelPlan(), ids, nodes)


def test_same_body_separate_environments_and_nested_code(tmp_path):
    def factory(start):
        def change(*args, delta=1, **kwargs):
            nonlocal start
            start += delta
            return (start + n for n in args)
        return change

    left, right = factory(1), factory(2)
    graph = capture(left=left, alias=left, right=right)
    program = prepare(graph)
    report = inventory(program)
    assert graph.roots["left"] == graph.roots["alias"]
    assert report["functions_indexed"] == 2
    assert report["code_objects"] == 2
    assert report["code_without_live_function"] == 1
    unit = next(unit for unit in program.units if unit.functions)
    assert unit.functions == (graph.roots["left"], graph.roots["right"])
    assert {"varargs", "varkw", "cells", "keyword_only", "defaults"} <= unit.requirements
    target = tmp_path / "report.json"
    write_discovery_report(program, target, audit=True)
    data = json.loads(target.read_text())
    assert data["inventory"]["functions_indexed"] == 2
    assert data["native_preflight"] is None
    assert left.__closure__[0].cell_contents == 1


def test_source_coverage_does_not_execute_bootstrap(tmp_path):
    path = tmp_path / "module.py"
    source = "def run(): return 17\nraise RuntimeError('bootstrap')\n"
    path.write_text(source)
    body = next(c for c in compile(source, str(path), "exec", dont_inherit=True).co_consts
                if hasattr(c, "co_code"))
    program = prepare(capture(body=body))
    assert source_coverage(program)["code_objects"] == {"matched": 1}
    path.write_text(source.replace("17", "18"))
    assert source_coverage(program)["code_objects"] == {"different_code": 1}
    path.unlink()
    assert source_coverage(program)["code_objects"] == {"no_source_file": 1}


def test_unbound_dynamic_code_and_shared_cycles():
    cycle = []
    cycle.append(cycle)
    program = prepare(capture(state=cycle, fn=eval("lambda x: x")))
    assert source_coverage(program)["functions"] == {"no_source_file": 1}
    assert program.graph.nodes[0].references == (("0", 0),)


def test_dangling_reference_rejected_before_emission():
    graph = capture(value=1)
    bad = replace(graph.nodes[0], references=(("other", -1),))
    with pytest.raises(ValueError, match="Invalid reference"):
        prepare(replace(graph, nodes=(bad,)))


def test_stack_depths_on_exception_iteration_and_resume():
    async def process(values):
        try:
            async for item in values:
                if item:
                    yield item
        except ValueError:
            yield None

    body = lower_code(process.__code__)
    depths = block_depths(body)
    assert depths[0] == 0
    assert all(depths[handler.target] == handler.stack_depth + 1 + handler.push_last_instruction
               for handler in body.handlers)


def test_invalid_stack_fails_validation():
    body = lower_code((lambda: 1).__code__)
    first = body.blocks[0]
    broken = replace(first.instructions[0], stack_delta=-1)
    block = replace(first, instructions=(broken, *first.instructions[1:]))
    with pytest.raises(ValueError, match="invalid output depth"):
        block_depths(replace(body, blocks=(block,)))


@pytest.mark.skipif(sys.version_info[:2] != (3, 13), reason="CPython 3.13 lowering")
def test_source_free_factory_binds_cells_defaults_without_running_module():
    from types import CodeType

    from tigrbl_kernel.executable.code_units import lower_units

    module = compile(
        "def factory(n):\n"
        "    def inner(x=1, *, y=2): return n+x+y\n"
        "    return inner\n"
        "raise RuntimeError('must not run')\n",
        "<generated>", "exec", dont_inherit=True,
    )
    factory = next(value for value in module.co_consts if type(value) is CodeType)
    graph = lower_code(factory)
    ops = list(lower_units(graph))
    bound, = (op for op in ops if op.opcode == "BIND_FUNCTION")
    assert bound.references[0].value.co_name == "inner"
    assert bound.references[1].value == (8, 2, 1)
    assert bound.stack_delta == -2
    assert not any(op.opcode in {"MAKE_FUNCTION", "SET_FUNCTION_ATTRIBUTE"} for op in ops)


def test_reachability_preserves_strong_aliases_excludes_weak_ownership():
    from weakref import ref

    class State:
        pass

    state = State()
    reference = ref(state)
    closure = prepare(capture(handle=reference)).reachability
    assert not closure.owns(state)
    assert closure.report()["weak_only_targets"] == 1
    closure = prepare(capture(handle=reference, state=state)).reachability
    assert closure.owns(state)
    assert closure.report()["weak_only_targets"] == 0


def test_runtime_boundary_is_identity_checked_and_does_not_run_snapshot():
    from abc import abstractmethod

    class Owner:
        __tgpkhot_startup__ = ("open", ("handle",), "snapshot")

        def open(self, payload):
            self.handle = payload

        def snapshot(self):
            raise AssertionError("analysis must not snapshot")

    owner = Owner()
    owner.handle = object()
    closure = prepare(capture(owner=owner, host=abstractmethod)).reachability
    assert closure.owns(owner)
    assert not closure.owns(owner.handle)
    assert closure.host[id(abstractmethod)] == ("abc", "abstractmethod")
    assert closure.groups[id(owner)].fields == ("handle",)


def test_runtime_attribute_read_is_not_an_independent_resource_alias():
    class Owner:
        __tgpkhot_startup__ = ("open", ("resource",))

        def open(self):
            self.resource = object()

    owner = Owner()
    owner.open()

    def read():
        return owner.resource

    analysis = prepare(capture(read=read)).reachability
    assert analysis.owns(owner)
    assert not analysis.owns(owner.resource)
    assert not analysis.issues
    assert prepare(capture(read=read, alias=owner.resource)).reachability.issues


def test_weak_ownership_follows_real_storage_without_claiming_external_references(monkeypatch):
    from collections import deque
    from types import ModuleType
    from weakref import ref
    from tigrbl_kernel.executable.graph import capture_app

    class Holder:
        __slots__ = ("items",)

    class Target:
        pass

    module = ModuleType("owner_paths")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    module.left = module.right = Holder()
    target, external = Target(), Target()
    module.left.items = deque([target, module.left])
    module.refs = (ref(target), ref(external))
    exec("async def gateway(scope, receive, send): return refs", vars(module))
    graph = capture_app(None, module.gateway, max_nodes=10000, include_native_state=True)
    reach = prepare(graph).reachability
    assert reach.owns(target)
    assert not reach.owns(external)
    assert {key for _, _, key, _ in graph.weak_bindings} == {"left", "right"}
    assert reach.report()["weak_carrier_targets"] == 1
    assert reach.report()["weak_only_targets"] == 1
