import sys
from dataclasses import replace
import math
from types import FunctionType
from uuid import UUID

import pytest

from tigrbl_kernel import build_kernel_plan, capture_executable_graph
from tigrbl_kernel.executable.graph import _capture, capture_app
from tigrbl_kernel.executable.ir import Effect, ReferenceKind
from tigrbl_kernel.executable.lower import lower_code, rebuild_python_code


def test_capture_preserves_aliases_cycles_slots_and_descriptors():
    calls = []

    class Service:
        __slots__ = ("state",)

        @property
        def computed(self):
            calls.append("descriptor ran")
            return self.state

        def use(self, fallback=None):
            return self.state or fallback

    service = Service()
    service.state = [service, service]
    bound = service.use

    def closure(default=service):
        return bound() or default

    roots, nodes = _capture({"function": closure, "bound": bound, "service": service}, 10_000)
    function = dict(nodes[roots["function"]].references)
    defaults = dict(nodes[function["defaults"]].references)
    method = dict(nodes[roots["bound"]].references)
    assert defaults["0"] == roots["service"] == method["receiver"]
    state_id = next(ref for label, ref in nodes[roots["service"]].references if label.endswith(":state"))
    assert dict(nodes[state_id].references) == {"0": roots["service"], "1": roots["service"]}
    assert any(node.value is Service.computed.fget for node in nodes)
    assert any(node.kind == "code" and node.code.blocks for node in nodes)
    assert calls == []


def test_capture_fails_instead_of_truncating_an_identity_graph():
    with pytest.raises(ValueError, match="exceeds 1"):
        _capture({"list": [object()]}, 1)


def test_capture_follows_a_direct_module_attribute_to_a_native_boundary():
    def calculate():
        return math.sqrt(4)

    roots, nodes = _capture({"entry": calculate}, 100)
    references = dict(nodes[roots["entry"]].references)
    assert nodes[references["global:math"]].kind == "module"
    sqrt = nodes[references["attribute:math.sqrt"]]
    assert sqrt.value is math.sqrt
    assert sqrt.kind == "native"


def test_capture_follows_already_loaded_imports_and_local_module_aliases():
    def calculate():
        from math import cos, sqrt

        alias = math
        return sqrt(4) + cos(3) + alias.sin(2)

    roots, nodes = _capture({"entry": calculate}, 100)
    references = dict(nodes[roots["entry"]].references)
    assert nodes[references["attribute:math.sqrt"]].value is math.sqrt
    assert nodes[references["attribute:math.cos"]].value is math.cos
    assert nodes[references["attribute:math.sin"]].value is math.sin


def test_callable_inventory_keeps_bound_receiver_closure_and_exception_callback():
    events = []

    def callback():
        events.append("ran")

    def recover():
        return "recovered"

    class Registry(dict):
        pass

    class Application:
        def __init__(self):
            self.callbacks = Registry(on_error=recover)

        async def __call__(self, scope, receive, send):
            try:
                callback()
                await receive()
            except ValueError:
                return self.callbacks["on_error"]()

    app = Application()
    graph = capture_app(None, app, max_nodes=10_000)
    entry = graph.nodes[graph.roots["entry"]]
    refs = dict(entry.references)
    assert refs["receiver"] == graph.roots["app"]
    body = graph.nodes[dict(graph.nodes[refs["function"]].references)["code"]].code
    assert body.handlers
    assert all(any(graph.nodes[index].value is fn for index in graph.callable_nodes)
               for fn in (Application.__call__, callback, recover))
    assert not events


def test_lifter_retains_branches_exception_regions_and_suspension():
    async def handler(flag, fetch):
        try:
            if flag:
                return await fetch()
            return None
        except ValueError:
            return "fallback"

    graph = lower_code(handler.__code__)
    assert any(len(block.successors) == 2 for block in graph.blocks)
    assert {item.target for item in graph.handlers} <= {
        block.instructions[0].offset for block in graph.blocks
    }
    assert graph.handlers
    assert any(block.exception_targets for block in graph.blocks)
    assert any(
        instruction.opcode == "YIELD_VALUE" and instruction.effects & Effect.SUSPEND
        for block in graph.blocks
        for instruction in block.instructions
    )


def test_lowering_round_trips_dynamic_calls_attributes_and_exceptions():
    def entry(obj, callback):
        try:
            return callback(obj.value)
        except ValueError:
            return "fallback"

    class Object:
        @property
        def value(self):
            return 2

    graph = lower_code(entry.__code__)
    rebuilt = rebuild_python_code(graph)
    assert rebuilt.co_code == entry.__code__.co_code
    rebuilt_fn = FunctionType(rebuilt, entry.__globals__)
    assert rebuilt_fn(Object(), str) == entry(Object(), str) == "2"

    def reject(value):
        raise ValueError

    assert rebuilt_fn(Object(), reject) == entry(Object(), reject) == "fallback"
    assert any(
        ref.kind is ReferenceKind.NAME and ref.value == "value"
        for block in graph.blocks for ins in block.instructions for ref in ins.references
    )


def test_reference_backend_preserves_extended_operands():
    source = "\n".join(f"field{index} = {index}" for index in range(400))
    code = compile(source, "<wide-operands>", "exec")
    graph = lower_code(code)
    assert any(
        ins.opcode == "EXTENDED_ARG" for block in graph.blocks for ins in block.instructions
    )
    assert rebuild_python_code(graph).co_code == code.co_code


def test_capture_reuses_the_built_routes_handler_and_dependencies():
    pytest.importorskip("tigrbl")
    from tigrbl import TableBase, TigrblApp, hook_ctx
    from tigrbl._spec import OpSpec
    from tigrbl.factories.engine import mem
    from tigrbl.orm.mixins import GUIDPk

    calls = []

    def require_access():
        calls.append("security dependency executed")

    async def lookup(item_id: UUID):
        calls.append("route handler executed")
        return {"item": str(item_id)}

    class Record(TableBase, GUIDPk):
        __tablename__ = "native_capture_record"
        __tigrbl_ops__ = (OpSpec(alias="read", target="read", secdeps=(require_access,)),)

        @hook_ctx(ops="read", phase="PRE_HANDLER")
        def audit(cls, ctx):
            calls.append("hook executed")

    app = TigrblApp(mount_system=False, engine=mem(async_=False))
    app.include_table(Record)
    app.get("/records/{item_id}")(lookup)
    runtime = app.runtime
    runtime_plan = build_kernel_plan(app)
    graph = capture_executable_graph(app)
    assert graph.plan == replace(runtime_plan, phase_trees={}, packed=None)
    assert graph.plan.phase_chains is runtime_plan.phase_chains
    assert any("/records/{item_id}" == row["path"] for row in graph.plan.proto_indices["http.rest"]["templated"])
    assert any(node.value is lookup for node in graph.nodes)
    assert any(node.value is require_access for node in graph.nodes)
    assert any(node.value is Record.audit.__func__ for node in graph.nodes)
    assert calls == []


    # Follow the built gateway to the selected executor without running it.
    if sys.version_info[:2] == (3, 13):
        from tigrbl_kernel.asgi_dispatch import (
            KernelAsgiApp, dispatch_scope, invoke_with_channel,
        )
        from tigrbl_kernel.executable.interpreter import IdentityFlow

        entry = graph.nodes[graph.roots["entry"]].value
        flow = IdentityFlow(graph).run(entry)
        edges = {(owner, target) for owner, _, target, _ in flow.edges}
        executor = runtime.executors[runtime.default_executor]
        for caller, target in (
            (entry.__func__, type(runtime).dispatch_asgi),
            (type(runtime).dispatch_asgi, KernelAsgiApp.__call__),
            (KernelAsgiApp.__call__, dispatch_scope),
            (dispatch_scope, KernelAsgiApp.invoke),
            (dispatch_scope, KernelAsgiApp._bind_session),
            (KernelAsgiApp.invoke, KernelAsgiApp._invoke_context),
            (KernelAsgiApp._invoke_context, invoke_with_channel),
            (invoke_with_channel, type(executor).invoke),
        ):
            assert (id(caller), id(target)) in edges, (caller, target)
        assert calls == []
