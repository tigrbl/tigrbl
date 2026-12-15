import math
from types import MappingProxyType, ModuleType, SimpleNamespace

import pytest

from tigrbl_kernel.executable.graph import ExecutableGraph, _capture
from tigrbl_kernel.executable.dispatch import inner_dispatch_roots
from tigrbl_kernel.executable.link import Disposition, link_executable_graph, linker_report
from tigrbl_kernel.models import KernelPlan, OpMeta


def _link(*, target_modules=(), **values):
    roots, nodes = _capture(values, 1_000)
    return link_executable_graph(
        ExecutableGraph(KernelPlan(), roots, nodes), target_modules=target_modules
    )


def test_link_resolves_inner_session_methods_to_operation_and_callable_nodes():
    def adapter():
        return "adapter"

    def step():
        return "inner operation"

    def handler():
        return None

    class Widget:
        rpc = SimpleNamespace(create=adapter)

    router = SimpleNamespace(tables={"widgets": Widget})
    handler.__tigrbl_inner_rpc_router__ = router
    route = SimpleNamespace(handler=handler, protocol="ws", path_template="/control")
    app = SimpleNamespace(websocket_routes=(route, route))
    plan = KernelPlan(opmeta=(OpMeta(Widget, "create", "create"),))
    kernel = SimpleNamespace(_build_op=lambda model, alias: {"HANDLER": [step]})
    values, calls, issues = inner_dispatch_roots(kernel, app, plan)
    assert not issues
    assert {call.method for call in calls} == {"Widget.create", "widgets.create"}
    assert all(values[call.adapter] is adapter for call in calls)
    assert all(values[call.phases]["HANDLER"] == [step] for call in calls)

    roots, nodes = _capture(values, 1_000)
    graph = ExecutableGraph(plan, roots, nodes, calls, issues)
    linked = link_executable_graph(graph)
    assert [(call.method, call.operation, call.phases) for call in linked.inner_calls] == [
        (call.method, 0, roots[call.phases]) for call in calls
    ]
    assert all(nodes[call.adapter].value is adapter for call in linked.inner_calls)

    Widget.rpc.unplanned = adapter
    values, calls, issues = inner_dispatch_roots(kernel, app, plan)
    roots, nodes = _capture(values, 1_000)
    rejected = link_executable_graph(ExecutableGraph(plan, roots, nodes, calls, issues))
    assert any(
        blocker.reason == "inner_dispatch_unresolved"
        and blocker.detail == "widgets.unplanned has no kernel operation entry"
        for blocker in rejected.blockers
    )


def test_link_retains_identity_and_does_not_embed_live_values():
    shared = [b"\x00\xff"]
    shared.append(shared)
    linked = _link(first=shared, second=shared)
    linked.require_resolved()
    assert linked.roots["first"] == linked.roots["second"]
    row = linked.records[linked.roots["first"]]
    assert row.disposition is Disposition.EMBEDDED
    assert row.references[1] == ("1", row.node)
    assert linked.records[row.references[0][1]].payload == ("bytes", "00ff")


def test_link_distinguishes_a_declared_module_and_native_symbol():
    def compute():
        return math.sqrt(4)

    pending = _link(entry=compute)
    with pytest.raises(ValueError, match=r"module_not_declared: math"):
        pending.require_resolved()
    report = linker_report(pending, include_blockers=True)
    assert any(row["path"] == ["entry", "global:math"] for row in report["blockers"])
    assert any(row["detail"] == "math.sqrt" for row in report["blockers"])

    linked = _link(entry=compute, target_modules=("math",))
    linked.require_resolved()
    assert any(row.recipe == "resolve_native_symbol" and row.payload == ("math", "sqrt")
               for row in linked.records)


def test_link_interns_a_shared_function_namespace():
    namespace = {"__name__": "example", "value": 35}
    exec("def first(): return value\ndef second(): return value", namespace)
    linked = _link(first=namespace["first"], second=namespace["second"])
    linked.require_resolved()
    first, second = (linked.records[linked.roots[name]] for name in ("first", "second"))
    assert first.payload[1] == second.payload[1]
    linked_namespace = linked.namespaces[first.payload[1]]
    assert linked_namespace.module == "example"
    assert linked.records[dict(linked_namespace.bindings)["value"]].payload == ("int", "0x23")


def test_link_does_not_claim_runtime_namespace_lookup_or_mapping_view_is_resolved():
    def lookup():
        return globals()["value"]

    report = linker_report(_link(view=MappingProxyType({}), entry=lookup), include_blockers=True)
    assert report["blocker_counts"]["dynamic_namespace_unresolved"] == 1
    assert report["blocker_counts"]["mapping_view_backing_unbound"] == 1


def test_link_rejects_a_module_with_a_different_identity_from_the_declared_import():
    pending = _link(target_modules=("math",), state={"dependency": ModuleType("math")})
    report = linker_report(pending, include_blockers=True)
    assert report["blockers"] == [{
        "node": 2, "reason": "module_identity_unbound", "detail": "math",
        "path": ["state", "field:dependency"],
    }]


def test_link_reports_custom_builtins_instead_of_using_the_host_mapping():
    namespace = {"__builtins__": {"len": len}}
    exec("def entry(): return len(())", namespace)
    pending = _link(entry=namespace["entry"])
    assert linker_report(pending)["blocker_counts"] == {"custom_builtin_namespace": 1}


def test_link_reports_import_instruction_with_offset():
    def lookup():
        import math

        return math.sqrt(4)

    report = linker_report(_link(entry=lookup), include_blockers=True)
    assert any(
        row["reason"] == "import_target_unresolved" and row["detail"] == "math" and row["offset"] > 0
        for row in report["blockers"]
    )
    _link(entry=lookup, target_modules=("math",)).require_resolved()


def test_indexed_session_uses_only_linked_methods_and_actual_carrier():
    def carrier():
        pass

    def handler():
        pass

    chain = {"HANDLER": [handler]}
    methods = {"Service.lookup": {"meta_index": 0}}
    path = "/tenant/{name}"
    plan = KernelPlan(
        opmeta=(OpMeta(object, "get", "get"),),
        phase_chains={0: chain},
        source_sessions={("ws", path): (carrier, handler)},
        proto_indices={"ws": {"rpc_methods": {path: methods}}},
    )
    roots, calls, issues = inner_dispatch_roots(None, object(), plan)
    assert not issues
    call, = calls
    assert (call.method, call.operation) == ("Service.lookup", 0)
    assert roots[call.session] is carrier
    assert roots[call.adapter] is handler
    assert roots[call.phases] is chain
    methods["Service.missing"] = {"meta_index": 1}
    _, _, issues = inner_dispatch_roots(None, object(), plan)
    assert "Service.missing" in issues[0][2]
