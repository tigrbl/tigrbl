import sys

import pytest

from tigrbl_kernel.executable.analysis import Analysis, analyze
from tigrbl_kernel.executable.lower import lower_code

pytestmark = pytest.mark.skipif(sys.version_info[:2] != (3, 13), reason="CPython 3.13")


def test_join_and_loop_widening():
    def run(flag, again):
        active = False
        while flag:
            active = True
            flag = again
        if active:
            return 1
        return 2

    facts = analyze(lower_code(run.__code__), {})
    assert not facts.branches
    assert len(facts.returns) == 2


def test_bounded_string_products_widen_without_user_conversions():
    from tigrbl_kernel.executable.values import Names, UNKNOWN, string_product, string_substitution

    class Unknown:
        def __str__(self):
            raise AssertionError("compiler invoked user conversion")

    keys = Names(frozenset(("a", "b")))
    assert string_product(("x", keys, keys)).values == {"xaa", "xab", "xba", "xbb"}
    assert string_substitution("prefix.%s", keys).values == {"prefix.a", "prefix.b"}
    assert string_substitution("%s", Unknown()) is UNKNOWN
    assert string_substitution("%999999999s", "x") is UNKNOWN
    assert string_product([keys] * 6) is UNKNOWN
    assert string_product(("a" * 65536, "b")) is UNKNOWN


def test_direct_call_fixed_point_without_executing_callee():
    from types import SimpleNamespace
    namespace = {}
    exec("def first():\n if second(): return 1\n return 2\n"
         "def second(): return third()\n"
         "def third(): side_effect(); return False", namespace)
    nodes = {id(v.__code__): SimpleNamespace(code=lower_code(v.__code__))
             for k, v in namespace.items() if not k.startswith("_")}
    first = namespace["first"]
    graph = nodes[id(first.__code__)].code
    facts = Analysis(nodes, {}, {}).resolve(first, graph)
    assert facts.result() == 2
    assert len(facts.branches) == 1
    assert not Analysis(nodes, {id(namespace): {"second"}}, {}).resolve(first, graph).branches


def test_exceptional_path_keeps_both_returns():
    def run(fn):
        try:
            fn()
        except Exception:
            return False
        return True

    assert len(analyze(lower_code(run.__code__), {}).returns) == 2


def test_argument_proofs_do_not_assume_unknown_or_invoke_comparison():
    def choose(mode):
        if mode == "first":
            return 1
        return 2

    body = lower_code(choose.__code__)
    assert not analyze(body, {}).branches
    assert analyze(body, {}, arguments={0: "first"}).result() == 1
    assert analyze(body, {}, arguments={0: "second"}).result() == 2


def retention_for(app):
    from tigrbl_kernel.executable.graph import capture_app
    from tigrbl_kernel.executable.reachability import Reachability

    return Reachability(capture_app(None, app, max_nodes=None))


def test_bound_method_closure_and_field_liveness():
    class Service:
        def __init__(self):
            self.count = 0
            self.build = 2j

        def provision(self):
            return eval("self.build")

        def advance(self):
            self.count += 1
            return self.count

        async def __call__(self, scope, receive, send):
            return self.advance()

    app = Service()
    analysis = retention_for(app)
    assert not analysis.owns(Service.provision)
    assert analysis.owns(Service.advance)
    assert analysis.retention.omitted[id(app)] == {"build"}


@pytest.mark.parametrize("mode", ["dynamic", "callback", "alias"])
def test_receiver_escape_retains_namespace(mode):
    class Service:
        def inspect(self):
            return self.secret

        async def __call__(self, scope, receive, send):
            return getattr(self, scope)()

    if mode == "callback":
        Service.__call__ = lambda self, scope, receive, send: self.inspect
    if mode == "alias":
        Service.__call__ = lambda self, scope, receive, send: self.inspect()
    app = Service()
    app.secret = 4
    if mode == "alias":
        app.other = app
    analysis = retention_for(app)
    assert analysis.owns(Service.inspect)
    assert not analysis.retention.omitted


def test_finite_values_keep_every_alternative_or_widen():
    from tigrbl_kernel.executable.values import Names, UNKNOWN, join

    result = join("a", "b")
    assert result == Names(frozenset({"a", "b"}))
    assert join(result, "a") is result
    assert join(result, UNKNOWN) is UNKNOWN
    for i in range(40):
        result = join(result, str(i))
    assert result is UNKNOWN


@pytest.mark.parametrize("source,allowed", [("n + 1", True), ("plugin", False), ("locals()", False)])
def test_generated_namespace_observers(source, allowed, monkeypatch):
    from types import ModuleType
    from tigrbl_kernel.executable.code_units import lower_units

    module = ModuleType("probe_plugin")
    module.n = 1
    monkeypatch.setitem(sys.modules, module.__name__, module)
    namespace = {}
    exec("def read():\n"
         "    import probe_plugin as plugin\n"
         "    n = plugin.n\n"
         f"    return eval({source!r})", namespace)
    fn = namespace["read"]
    ops = lower_units(lower_code(fn.__code__), fn.__globals__, fn.__builtins__)
    assert any(op.opcode == "IMPORT_CAPTURED" for op in ops) is allowed


def test_inherited_property_uses_derived_override_and_shared_base_stays_live():
    class Base:
        def transform(self):
            return 0

        @property
        def payload(self):
            return self.transform()

        async def __call__(self, scope, receive, send):
            return self.payload

    class Derived(Base):
        def transform(self):
            return self.value

    app = Derived()
    app.value = 4
    analysis = retention_for(app)
    assert analysis.owns(Derived.transform)
    assert not analysis.owns(Base.transform)
    assert "value" not in analysis.retention.omitted[id(app)]
    app.shared = Base
    assert retention_for(app).owns(Base.transform)


def test_alias_worklist_tracks_local_join_recursion_and_positional_helpers():
    ns = {}
    exec("def route(flag, target):\n"
         "    if flag: return route(False, target)\n"
         "    return target.read()\n"
         "class S:\n"
         "    def read(self): return self.count\n"
         "    def unused(self): return 0\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        other = self\n"
         "        if scope: other = self\n"
         "        return route(scope, other)", ns)
    app = ns["S"]()
    app.count = 4
    flow = retention_for(app)
    assert not flow.owns(type(app).unused)
    assert flow.owns(type(app).read)
    report, = flow.retention.flows.values()
    # The recursive route(False, target) is distinct from route(scope, target).
    assert report["contexts"] == 4
    assert report["literal_contexts"] == 1
    assert report["argument_edges"] >= 2
    assert not report["escapes"]


def test_shared_cell_and_global_receiver_keep_all_reads():
    class S:
        def read(self):
            return self.count

        def unused(self):
            return 0

        async def __call__(self, scope, receive, send):
            return read() + self.callback()

    app = S()
    app.count = 4

    def read():
        return app.read()

    ns = {"owner": app}
    exec("def other(): return owner.count", ns)
    app.callback = ns["other"]
    analysis = retention_for(app)
    assert analysis.owns(S.read)
    assert not analysis.owns(S.unused)
    report, = analysis.retention.flows.values()
    assert report["closure_functions"] == report["global_functions"] == 1


def test_unknown_argument_consumer_forces_retention():
    class S:
        def public(self):
            return 1

        async def __call__(self, scope, receive, send):
            return send(self)

    analysis = retention_for(S())
    assert analysis.owns(S.public)
    report, = analysis.retention.flows.values()
    assert report["escapes"][0]["reason"] == "unresolved argument consumer"


@pytest.mark.parametrize("escape", [True, False])
def test_keyword_and_property_return_aliases_propagate_to_fixpoint(escape):
    ns = {"__name__": "test_context"}
    result = "return value" if escape else "return value.read()"
    exec("def identity(*, item): return item\n"
         "def outer(o): return identity(item=o)\n"
         "class Service:\n"
         "    @property\n"
         "    def owner(self): return self\n"
         "    def unused(self): return 1\n"
         "    def read(self): return self.count\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        value = outer(self.owner)\n"
         f"        {result}", ns)
    service = ns["Service"]()
    service.count = 10
    a = retention_for(service)
    assert a.owns(type(service).unused) is escape
    facts, = a.retention.flows.values()
    assert facts["return_aliases"] == 3
    assert bool(facts["escapes"]) is escape


@pytest.mark.parametrize("body,retained", [
    ("return self.box.links['items'][0].read()", False),
    ("return self.box.links['items'][scope].read()", True),
    ("return self.box.links", True),
    ("return self.box.expose()", True),
    ("self.box.links['items'].append(scope)", True),
])
def test_heap_paths_require_every_consumer_to_be_known(body, retained):
    ns = {"__name__": "heap_checks"}
    exec("class Owner:\n"
         "    def read(self): return 7\n"
         "    def unused(self): return 0\n"
         f"    async def __call__(self, scope, receive, send): {body}\n"
         "class Box:\n"
         "    def expose(self): return self.links", ns)
    app = ns["Owner"]()
    app.box = ns["Box"]()
    app.box.links = {"items": [app]}
    analysis = retention_for(app)
    assert analysis.owns(type(app).unused) is retained
    assert analysis.owns(type(app).read)


def test_variadic_and_heap_return_flow():
    ns = {"__name__": "heap_calls"}
    exec("def bundle(*args, **kw): return {'both': (args[1], kw['other'])}\n"
         "class Service:\n"
         "    def read(self): return self.n\n"
         "    def unused(self): return 0\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        bag = bundle(scope, self, other=self)\n"
         "        return bag['both'][1].read()", ns)
    app = ns["Service"]()
    app.n = 7
    analysis = retention_for(app)
    assert not analysis.owns(type(app).unused)
    assert analysis.owns(type(app).read)


def test_heap_join_keeps_alias_on_either_branch():
    class Service:
        def read(self):
            return 3

        async def __call__(self, scope, receive, send):
            if scope:
                row = [self, None]
            else:
                row = [None, self]
            return row[0]

    assert retention_for(Service()).owns(Service.read)


@pytest.mark.parametrize("publish", [False, True])
def test_carrier_dispatch_distinguishes_publication_from_read(publish):
    ns = {"__name__": "carrier_dispatch"}
    statement = "scope['owner'] = self.owner" if publish else "return self.owner.read()"
    exec("class Carrier:\n"
         f"    def __call__(self, scope): {statement}\n"
         "class Holder:\n"
         "    def invoke(self, scope): return self.carrier(scope)\n"
         "class Service:\n"
         "    def read(self): return 3\n"
         "    def build_only(self): return 2\n"
         "    async def __call__(self, scope, receive, send): return self.holder.invoke(scope)", ns)
    app = ns["Service"]()
    app.holder = ns["Holder"]()
    app.holder.carrier = ns["Carrier"]()
    app.holder.carrier.owner = app
    analysis = retention_for(app)
    assert analysis.owns(type(app).build_only) is publish
    facts, = analysis.retention.flows.values()
    assert set(facts["carrier_types"]) == {"Carrier", "Holder"}
    if publish:
        assert any("externally observable" in item["reason"] for item in facts["escapes"])
    else:
        assert not facts["escapes"]


def test_carrier_cell_write_follows_alias_into_caller_mapping():
    class Dispatcher:
        def __call__(self, context):
            owner = self.owner
            context["endpoint"] = owner
            return lambda: (self, owner)

    class Service:
        def external(self):
            return 42

        async def __call__(self, scope, receive, send):
            return self.dispatcher(scope)

    app = Service()
    app.dispatcher = Dispatcher()
    app.dispatcher.owner = app
    analysis = retention_for(app)
    flow, = analysis.retention.flows.values()
    assert any("container at 'endpoint'" in e["reason"] for e in flow["escapes"])
    assert analysis.owns(Service.external)


def test_contexts_widen_recursion_and_respect_mutable_call_bindings():
    from types import SimpleNamespace

    ns = {}
    exec("def leaf(*, text): return eval(text)\n"
         "def middle(prefix): return leaf(text=prefix + '1')\n"
         "def recursive(n): return recursive(n + 'x')\n"
         "def entry(): return middle('3 + '), recursive('x')\n", ns)
    nodes = {}
    for name in ("leaf", "middle", "recursive", "entry"):
        fn = ns[name]
        nodes[id(fn)] = fn
        nodes[id(fn.__code__)] = SimpleNamespace(code=lower_code(fn.__code__))
    graph = nodes[id(ns["entry"].__code__)].code
    analysis = Analysis(nodes, {}, {})
    facts = analysis.contextual(ns["entry"], graph)
    assert list(facts.variants.values()) == [(ns["middle"], {0: "3 + "})]
    middle, = analysis.contexts[id(ns["middle"])].values()
    assert list(middle.variants.values()) == [(ns["leaf"], {0: "3 + 1"})]
    mutable = Analysis(nodes, {id(ns): {"leaf"}}, {})
    assert not mutable.contextual(ns["entry"], graph).variants


def test_context_worklist_propagates_through_deep_and_zero_argument_calls():
    from types import SimpleNamespace

    ns = {}
    exec("def entry(): return route()\n"
         "def route(): return step0('fixed')\n" +
         "".join(f"def step{i}(key): return step{i+1}(key)\n" for i in range(48)) +
         "def step48(key): return key + '.handler'\n", ns)
    nodes = {}
    for name, fn in ns.items():
        if name.startswith("__"):
            continue
        nodes[id(fn)] = fn
        nodes[id(fn.__code__)] = SimpleNamespace(code=lower_code(fn.__code__))
    analysis = Analysis(nodes, {}, {})
    fn = ns["entry"]
    result = analysis.contextual(fn, nodes[id(fn.__code__)].code)
    assert result.result() == "fixed.handler"
    assert analysis.metrics["context_edges"] == 50
    assert analysis.metrics["context_revisits"] >= 50


@pytest.mark.parametrize("capture", ["cell", "global"])
@pytest.mark.parametrize("publish", [True, False])
def test_private_service_is_pruned_only_when_every_use_is_closed(capture, publish):
    class Service:
        def read(self):
            return 2

        def configure(self, text):
            exec(text)

    service = Service()
    ns = {"service": service}
    body = "    send(service)\n" if publish else ""
    exec("async def gateway(scope, receive, send):\n" + body + "    return service.read()", ns)
    if capture == "cell":
        def wrap(instance):
            async def gateway(scope, receive, send):
                if publish:
                    send(instance)
                return instance.read()
            return gateway

        if publish:
            ns["gateway"] = wrap(service)
        else:
            async def only_read(scope, receive, send):
                return service.read()
            ns["gateway"] = only_read
    live = retention_for(ns["gateway"])
    assert live.owns(Service.read)
    assert live.owns(Service.configure) is publish


@pytest.mark.parametrize("second", ["'read'", "'build'", "scope"])
def test_same_receiver_different_argument_contexts(second):
    ns = {}
    exec("class Service:\n"
         "    def read(self): return 42\n"
         "    def build(self): return 0\n"
         "def choose(repo, *, mode):\n"
         "    if mode == 'read': return repo.read()\n"
         "    return repo.build()\n"
         "service = Service()\n"
         "async def gateway(scope, receive, send):\n"
         "    choose(service, mode='read')\n"
         f"    return choose(service, mode={second})", ns)
    cls = ns.pop("Service")
    live = retention_for(ns["gateway"])
    assert live.owns(cls.read)
    assert live.owns(cls.build) is (second != "'read'")
    flow = live.retention.captured[live.index_of(ns["service"])]
    assert flow["literal_contexts"] >= 1


@pytest.mark.parametrize("escape", [False, True])
def test_registry_instances_share_method_retention(escape):
    class Worker:
        def read(self):
            return 13

        def write(self):
            return 17

        def setup(self, text):
            exec(text)

    registry = {"first": Worker(), "second": Worker()}
    ns = {"registry": registry}
    emit = "    send(registry['second'])\n" if escape else ""
    exec("async def gateway(scope, receive, send):\n" + emit +
         "    return registry['first'].read(), registry['second'].write()", ns)
    live = retention_for(ns["gateway"])
    assert live.owns(Worker.read) and live.owns(Worker.write)
    assert live.owns(Worker.setup) is escape

def _identity_flow(entry):
    from types import SimpleNamespace
    from tigrbl_kernel.executable.graph import _capture
    from tigrbl_kernel.executable.interpreter import IdentityFlow

    _, nodes = _capture({"entry": entry}, None)
    return IdentityFlow(SimpleNamespace(nodes=nodes)).run(entry)


def test_bound_getter_return_reaches_callable_and_keyword_callback():
    ns = {"__name__": "pipeline_fixture"}
    exec("""
def relay(*, callback, value):
    return callback(value)

class Sink:
    def __call__(self, value):
        return relay(callback=self.write, value=value)
    def write(self, value):
        raise AssertionError("the compiler invoked a callback")

from abc import ABC
class Worker(ABC):
    def __init__(self):
        self.sink = Sink()
    def push(self, value):
        return self.sink(value)

class Ingress:
    def __init__(self):
        self.target = Worker()
    @property
    def worker(self):
        self.reads += 1
        return getattr(self, "target", None)
    def forward(self, value):
        return self.worker.push(value)
""", ns)
    app = ns["Ingress"]()
    flow = _identity_flow(app.forward)
    assert not hasattr(app, "reads")
    names = {flow.nodes[target].value.__qualname__ for _, _, target, _ in flow.edges}
    assert names >= {"Ingress.worker", "Worker.push", "Sink.__call__", "relay", "Sink.write"}


def test_constructor_field_write_revisits_reader_and_tracks_aliases():
    ns = {"__name__": "allocation_fixture"}
    exec("""
class Handler:
    def run(self):
        return self

class Box:
    def __init__(self, handler):
        self.callback = handler
    def execute(self):
        return self.callback.run()

def entry():
    box = Box(Handler())
    other = box
    return other.execute()
""", ns)
    flow = _identity_flow(ns["entry"])
    assert len(flow.heap.sites) == 2
    assert flow.returns[id(ns["entry"]), None] == {
        obj for obj, cls in flow.heap.classes.items() if cls is ns["Handler"]
    }


def test_receiver_union_keeps_both_implementations_and_unknown_input():
    ns = {"__name__": "union_fixture"}
    exec("""
class First:
    def run(self): return self
class Second:
    def run(self): return self
a, b = First(), Second()
def choose(x, y):
    if x:
        return a
    return b if y else y
def entry(x, y):
    return choose(x, y).run()
""", ns)
    flow = _identity_flow(ns["entry"])
    assert flow.returns[id(ns["entry"]), None] == {id(ns["a"]), id(ns["b"])}


def test_registry_candidates_survive_branch_and_shared_update():
    ns = {"__name__": "registry_fixture"}
    exec("""
class Default:
    def run(self): return self
class Replacement:
    def run(self): return self
a, b = Default(), Replacement()
registry = {"default": a}
def change(table):
    table["default"] = b
def entry(key):
    selected = key or "default"
    change(registry)
    return registry.get(selected).run()
""", ns)
    flow = _identity_flow(ns["entry"])
    assert flow.returns[id(ns["entry"]), None] == {id(ns["a"]), id(ns["b"])}
    assert sum(flow.heap.versions.values()) == 1


def test_lookup_does_not_call_custom_key_equality():
    class Key:
        def __hash__(self):
            return hash("field")

        def __eq__(self, other):
            raise AssertionError("user equality must not execute")

    mapping = {Key(): "hidden"}

    def entry():
        return mapping["field"]

    flow = _identity_flow(entry)
    assert not flow.returns[id(entry), None]


def _dispatch_table():
    def double(x):
        return 2 * x

    def triple(x):
        return 3 * x

    def dynamic(source):
        return eval(source)

    return {"left": double, "right": triple, "other": dynamic}


def test_finite_callback_union_and_registry_alias_liveness():
    table = _dispatch_table()

    async def entry(scope, receive, send):
        key = "left" if scope else "right"
        alias = table
        return alias[key](4)

    live = retention_for(entry)
    assert live.owns(table["left"]) and live.owns(table["right"])
    assert not live.owns(table["other"])
    assert live.liveness.omitted[id(table)] == {"other"}
    sites, = live.liveness.closed.values()
    targets, = sites.values()
    assert targets == {id(table["left"]), id(table["right"])}
    assert set(table) == {"left", "right", "other"}


@pytest.mark.parametrize("use", [
    "return table['left' if scope else receive](scope)",
    "send(table); return table['left'](scope)",
    "alias = table; alias['left'] = receive; return table['left'](scope)",
    "return table.get(scope)",
    "alias = table.get; send(alias); return table['right'](scope)",
    "return list(table), table['left']",
    "return table, table['left']",
    "return globals(), table['left']",
    "return table['left'], table",
    "return table['left'] if scope else table[receive]",
])
def test_opaque_or_mutated_selection_is_not_pruned(use):
    table = _dispatch_table()
    ns = {"table": table}
    exec(f"async def entry(scope, receive, send): {use}", ns)
    live = retention_for(ns["entry"])
    assert live.owns(table["other"])
    assert id(table) not in live.liveness.omitted


def test_registry_helper_reads_and_multiple_owners_are_unioned():
    table = _dispatch_table()
    ns = {"one": table, "two": table}
    exec("""
def lookup(mapping, key):
    return mapping.get(key)
def helper():
    return two["right"]
async def entry(scope, receive, send):
    return helper(), lookup(one, "left")
""", ns)
    live = retention_for(ns["entry"])
    assert live.liveness.omitted[id(table)] == {"other"}
    ns["helper"] = lambda: table
    assert retention_for(ns["entry"]).owns(table["other"])


def test_dropped_entry_cannot_remove_separately_reachable_body():
    table = _dispatch_table()
    direct = table["other"]

    async def entry(scope, receive, send):
        return table["left"], direct

    live = retention_for(entry)
    assert live.owns(direct)
    assert not live.owns(table["right"])


def test_unrestricted_argument_keeps_function_choice_open():
    from tigrbl_kernel.executable.graph import capture_app
    from tigrbl_kernel.executable.interpreter import IdentityFlow
    from tigrbl_kernel.executable.targets import CallTargets
    from tigrbl_kernel.executable.reachability import Reachability

    ns = {"__name__": "choice_fixture"}
    exec("""
def a(): return 1
def b(): return 2
def closed(flag):
    fn = a if flag else b
    return fn()
def mixed(flag, unknown):
    fn = a if flag else unknown
    return fn()
""", ns)
    for name in ("closed", "mixed"):
        entry = ns[name]
        graph = capture_app(None, entry, max_nodes=None)
        flow = IdentityFlow(graph)
        proof = CallTargets(flow, {}, Reachability(graph).liveness)
        body = flow.nodes[id(entry.__code__)].code
        ops = [op for block in body.blocks for op in block.instructions]
        proof.inspect_body(entry, 0, ops, {op.offset for op in ops})
        if name == "closed":
            assert list(proof.closed.values()) == [{id(ns["a"]), id(ns["b"])}]
            assert not proof.reasons
        else:
            assert not proof.closed
            assert list(proof.alternatives.values()) == [{id(ns["a"])}]
            assert sum(proof.reasons.values()) == 1


def test_exceptional_aliases_and_weak_observers_retain_full_table():
    import weakref

    table = _dispatch_table()
    observer = weakref.ref(table["other"])

    def exceptional(scope):
        try:
            return table["left"](scope)
        except ValueError:
            return table[scope]

    def observed(scope):
        return table["left"](scope), observer()

    assert retention_for(exceptional).owns(table["other"])
    assert retention_for(observed).owns(table["other"])


@pytest.mark.parametrize("publish", [False, True])
def test_private_callable_field_is_live_if_receiver_escapes(publish):
    class Service:
        async def __call__(self, scope, receive, send):
            return scope

    if publish:
        async def invoke(self, scope, receive, send):
            send(self)
        Service.__call__ = invoke

    def setup(source):
        return exec(source)

    app = Service()
    app.setup = setup
    assert retention_for(app).owns(setup) is publish
