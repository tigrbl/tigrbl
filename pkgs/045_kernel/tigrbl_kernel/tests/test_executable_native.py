import asyncio
from abc import ABC
from functools import partial
import platform
import shutil
import subprocess
import sys
from weakref import ref

import pytest

from tigrbl_kernel.executable.artifact import build_native_artifact


def marker_appender(suffix):
    def append_marker(value):
        return value + suffix

    return append_marker


append_marker = marker_appender(b"-native")


def counter_functions(initial):
    def set_next():
        nonlocal initial
        initial = initial + 1

    def current():
        return initial

    return set_next, current


bump, count = counter_functions(10)


class Rejected(ValueError):
    pass


class StateRegistry(dict):
    pass


class StatefulApp(ABC):
    __slots__ = ("offset", "registry", "alias")

    def __init__(self):
        self.offset = 40
        self.registry = StateRegistry(n=0)
        self.alias = self.registry

    @property
    def total(self):
        return self.offset + self.alias["n"]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        status = 500
        try:
            request = await receive()
            if request["body"] == b"reject":
                raise Rejected("rejected")
            bump()
            self.offset = self.offset + 1
            self.registry["n"] = self.registry["n"] + 1
            status, body = 200, b"accepted"
        except Rejected:
            status, body = 409, b"rejected"
        except ValueError:
            status, body = 422, b"receive failed"
        finally:
            await send({
                "type": "http.response.start", "status": status,
                "headers": [(b"x-state", b"linked")],
            })
        await send({"type": "http.response.body", "body": body})
        return count() + self.total


stateful_app = StatefulApp()


class FieldDescriptor:
    def __set_name__(self, owner, name):
        self.owner = owner
        self.name = name

    def __get__(self, instance, owner):
        if self.owner is not owner:
            raise RuntimeError("descriptor owner changed")
        return instance.data[self.name]


class MappingMeta(type):
    def __new__(cls, name, bases, namespace):
        namespace["mapped"] = b"linked"
        return type.__new__(cls, name, bases, namespace)

    def __setattr__(cls, name, value):
        raise RuntimeError("class setup is complete")


class MappedObject(metaclass=MappingMeta):
    value = FieldDescriptor()

    def __init__(self):
        self.data = {"value": b"descriptor"}


class VirtualModel(ABC):
    pass


VirtualModel.register(MappedObject)


def render_field(prefix, value):
    return prefix + value


class MappedApp:
    def __init__(self):
        self.model = MappedObject()
        self.reference = ref(self.model)
        self.dead = ref(MappedObject())
        self.render = partial(render_field, b"")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        if scope["type"] == "detach":
            self.model = None
            return self.reference() is None
        if self.dead() is not None:
            raise RuntimeError("dead reference revived")
        model = type(self.model)
        if type(model) is not MappingMeta:
            raise RuntimeError("metaclass changed")
        if not isinstance(self.model, VirtualModel):
            raise RuntimeError("virtual model registration was lost")
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": self.render(self.model.value + b":" + model.mapped)})


mapped_app = MappedApp()


async def transport(receive, send):
    connect = await receive()
    session = connect["session_id"]
    await send({"type": "webtransport.accept", "session_id": session})
    while True:
        event = await receive()
        if event["type"] == "webtransport.disconnect":
            return
        if event["type"] == "webtransport.stream.receive":
            await send({
                "type": "webtransport.stream.send", "session_id": session,
                "stream_id": event["stream_id"], "stream_direction": "bidi",
                "data": append_marker(event["data"]), "more": False,
            })
        if event["type"] == "webtransport.datagram.receive":
            await send({
                "type": "webtransport.datagram.send", "session_id": session,
                "datagram_id": event["datagram_id"], "data": append_marker(event["data"]),
            })


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        await receive()
        await send({"type": "lifespan.startup.complete"})
        await receive()
        await send({"type": "lifespan.shutdown.complete"})
        return
    if scope["type"] == "webtransport":
        await transport(receive, send)
        return
    event = await receive()
    await send({"type": "http.response.start", "status": 200})
    await send({"type": "http.response.body", "body": append_marker(event["body"])})


native_target = pytest.mark.skipif(
    (platform.system(), platform.machine(), sys.version_info[:2]) != ("Linux", "x86_64", (3, 13))
    or shutil.which("cc") is None,
    reason="requires Linux/amd64 CPython 3.13 and a C compiler",
)


@native_target
def test_native_preflight_reports_independent_blockers_before_writing_binary(tmp_path):
    import json

    from tigrbl_kernel.executable.emit_c import UnsupportedNativeCode

    opaque = 1 + 2j

    async def app(scope, receive, send):
        if scope["type"] == "locals":
            return vars()
        if scope["type"] == "globals":
            return globals()
        return opaque

    artifact = tmp_path / "app.bin"
    artifact.write_bytes(b"previous export")
    report = tmp_path / "discovery.json"
    with pytest.raises(UnsupportedNativeCode, match="3 native export blockers"):
        build_native_artifact(app, artifact, discovery_report=report)

    assert artifact.read_bytes() == b"previous export"
    preflight = json.loads(report.read_text(encoding="utf-8"))["native_preflight"]
    assert preflight["passed"] is False
    assert preflight["blocker_counts"] == {"binding": 1, "lowering": 2}
    assert all(row["path"][0] == "entry" for row in preflight["blockers"])
    assert {row["opcode"] for row in preflight["blockers"] if row["stage"] == "lowering"} == {"LOAD_GLOBAL"}
    assert {row["detail"].rsplit(" ", 1)[-1] for row in preflight["blockers"] if row["stage"] == "lowering"} == {
        "'vars'", "'globals'",
    }


@native_target
def test_native_startup_rebuilds_metaclass_and_descriptor_identity(tmp_path):
    from tgpkhot.loader import load_program

    artifact = build_native_artifact(mapped_app, tmp_path / "mapped.bin")
    compiled = load_program(artifact)
    messages = []

    async def send(message):
        messages.append(message)

    async def exercise():
        await compiled({"type": "http"}, None, send)
        assert await compiled({"type": "detach"}, None, send)

    asyncio.run(exercise())
    assert messages == [
        {"type": "http.response.start", "status": 200},
        {"type": "http.response.body", "body": b"descriptor:linked"},
    ]


@native_target
def test_bundled_extension_preserves_native_dict_type_in_clean_process(tmp_path):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    import tgpkhot

    source = tmp_path / "dependency.c"
    source.write_text(r"""
#include <Python.h>

static PyObject *kind(PyObject *self, PyObject *ignored) {
    return PyUnicode_FromString("native");
}

static PyMethodDef methods[] = {{"kind", kind, METH_NOARGS, NULL}, {NULL}};
static PyTypeObject mapping = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "fixture_package.dependency.Mapping",
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_methods = methods,
};
static PyModuleDef definition = {
    PyModuleDef_HEAD_INIT, "fixture_package.dependency", NULL, -1, NULL,
};

PyMODINIT_FUNC PyInit_dependency(void) {
    mapping.tp_base = &PyDict_Type;
    if (PyType_Ready(&mapping) < 0) return NULL;
    PyObject *module = PyModule_Create(&definition);
    if (module && PyModule_Add(module, "api", PyCapsule_New(&mapping, "fixture_api", NULL)) < 0)
        Py_CLEAR(module);
    if (module && PyModule_AddObjectRef(module, "Mapping", (PyObject *)&mapping) < 0)
        Py_CLEAR(module);
    return module;
}
""", encoding="utf-8")
    import sysconfig

    binary = tmp_path / "dependency.so"
    subprocess.run([
        "cc", "-shared", "-fPIC", "-I", sysconfig.get_path("include"),
        "-o", str(binary), str(source),
    ], check=True)
    name = "fixture_package.dependency"
    spec = spec_from_file_location(name, binary)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    mapping_type = module.Mapping
    api = module.api
    describe = type(api).__repr__
    state = mapping_type(item=23)

    async def native_app(scope, receive, send):
        await send((module.api is api and type(api).__repr__ is describe, module.Mapping is mapping_type,
                    type(state) is mapping_type, state.kind(), state["item"]))

    sys.modules[name] = module
    try:
        artifact = build_native_artifact(native_app, tmp_path / "app.bin")
    finally:
        del sys.modules[name]
    binary.unlink()

    subprocess.run([sys.executable, "-I", "-S", "-c", """
import asyncio
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from tgpkhot.loader import load_program
async def verify():
    sent = []
    async def send(message):
        sent.append(message)
    await load_program(Path(sys.argv[2]))({}, None, send)
    assert sent == [(True, True, True, "native", 23)]
asyncio.run(verify())
""", str(Path(tgpkhot.__file__).parent.parent), str(artifact)], check=True)


@native_target
def test_native_constructor_receives_linked_nested_state(tmp_path):
    from pathlib import Path

    import tgpkhot

    schema_validator = pytest.importorskip("pydantic_core").SchemaValidator

    class Model:
        offset = 10

        @classmethod
        def add_offset(cls, value):
            return cls.offset + value

    Model.validator = schema_validator({
        "type": "function-after",
        "function": {"type": "no-info", "function": Model.add_offset},
        "schema": {"type": "int"},
        "metadata": {"model": Model},
    })
    alias = Model.validator

    async def native_app(scope, receive, send):
        validator = Model.validator
        await send((validator is alias, validator.validate_python(scope["input"])))

    artifact = build_native_artifact(native_app, tmp_path / "validator.bin")
    subprocess.run([sys.executable, "-I", "-S", "-c", """
import asyncio
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from tgpkhot.loader import load_program
async def verify():
    sent = []
    async def send(message):
        sent.append(message)
    app = load_program(Path(sys.argv[2]))
    assert "pydantic_core" not in sys.modules
    await app({"input": "32"}, None, send)
    assert sent == [(True, 42)]
    try:
        await app({"input": "invalid"}, None, send)
    except ValueError as error:
        assert type(error).__name__ == "ValidationError"
        assert error.errors()[0]["type"] == "int_parsing"
    else:
        raise AssertionError("native validator accepted invalid input")
    assert sent == [(True, 42)]
asyncio.run(verify())
""", str(Path(tgpkhot.__file__).parent.parent), str(artifact)], check=True)


@native_target
def test_native_startup_materializes_a_declared_resource(tmp_path):
    from tgpkhot.loader import load_program

    source = tmp_path / "asset.txt"
    source.write_bytes(b"embedded")

    async def file_app(scope, receive, send):
        await send({"type": "http.response.body", "body": source.read_bytes()})

    artifact = build_native_artifact(file_app, tmp_path / "asset.bin", resources=(source,))
    source.unlink()
    compiled = load_program(artifact)
    messages = []

    async def send(message):
        messages.append(message)

    async def exercise():
        await compiled({}, None, send)

    asyncio.run(exercise())
    assert messages == [{"type": "http.response.body", "body": b"embedded"}]


@native_target
def test_native_receiver_state_shared_cells_and_exception_edges(tmp_path):
    from tgpkhot.loader import load_program

    original = StatefulApp()
    compiled = load_program(build_native_artifact(original, tmp_path / "stateful.bin"))

    async def exercise(body, failure=None):
        sent = []

        async def receive():
            await asyncio.sleep(0)
            if failure is not None:
                raise failure
            return {"body": body}

        async def send(message):
            await asyncio.sleep(0)
            sent.append(message)

        result = await compiled({"type": "http"}, receive, send)
        return result, [sent[0]["status"], sent[1]["body"]]

    assert asyncio.run(exercise(b"allow")) == (53, [200, b"accepted"])
    assert asyncio.run(exercise(b"reject")) == (53, [409, b"rejected"])
    assert asyncio.run(exercise(b"", ValueError("receive failed"))) == (53, [422, b"receive failed"])
    assert asyncio.run(exercise(b"allow")) == (56, [200, b"accepted"])
    assert original.offset == 40
    assert original.registry["n"] == 0


@native_target
def test_compiled_app_awaits_and_calls_a_linked_native_function(tmp_path):
    from tgpkhot.loader import load_program

    compiled = load_program(build_native_artifact(app, tmp_path / "app.bin"))

    async def exercise(application):
        sent = []

        async def receive():
            await asyncio.sleep(0)
            return {"body": b"payload"}

        async def send(message):
            await asyncio.sleep(0)
            sent.append(message)

        await application({"type": "http"}, receive, send)
        return sent

    assert asyncio.run(exercise(compiled)) == asyncio.run(exercise(app))

    async def cancel(application):
        waiting = asyncio.Event()
        cleaned = asyncio.Event()

        async def receive():
            try:
                waiting.set()
                await asyncio.Future()
            finally:
                cleaned.set()

        async def send(message):
            raise AssertionError(message)

        async def start():
            await application({"type": "http"}, receive, send)

        task = asyncio.create_task(start())
        await waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cleaned.is_set()

    asyncio.run(cancel(compiled))


@native_target
def test_native_argument_layout_and_shared_defaults(tmp_path):
    from tgpkhot.loader import load_program

    history = []

    def collect(first, /, second=2, *tail, log=history, required, **extras):
        log.append(first)
        return second, tail, required, extras, log

    def read(log=history):
        return log

    async def gateway(scope, receive, send):
        return collect, read

    artifact = build_native_artifact(gateway, tmp_path / "abi.bin")
    compiled = load_program(artifact)
    invoke, snapshot = asyncio.run(compiled({}, None, None))
    assert invoke(1, required=3, first=9) == (2, (), 3, {"first": 9}, [1])
    assert invoke(4, 5, 6, 7, required=8)[-1] is snapshot()
    assert snapshot() == [1, 4]
    assert history == []
    with pytest.raises(TypeError, match="multiple values"):
        invoke(1, 2, second=3, required=4)
    with pytest.raises(TypeError, match="keyword-only"):
        invoke(1)


@native_target
def test_native_nested_code_and_collections(tmp_path):
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        count = scope["initial"]

        def change(*amounts, scale=1):
            nonlocal count
            for value in amounts:
                count += value * scale
            return count

        def read(prefix=scope["label"]):
            return f"{prefix}:{count!r:>3}"

        change(*scope["values"], **scope["options"])
        items = [f"{n!r}" for n in scope["values"] if n not in scope["skip"]]
        return change, read, items, {n: -n for n in scope["values"]}, {n for n in items}

    artifact = build_native_artifact(gateway, tmp_path / "functions.bin")
    compiled = load_program(artifact)
    scope = dict(initial=4, label="v", values=[1, 2, 3], options={"scale": 2}, skip={2})

    def run(fn):
        return asyncio.run(fn(scope, None, None))

    update, read, *collections = run(compiled)
    _, other, *_ = run(compiled)
    assert collections == list(run(gateway)[2:])
    assert read() == other() == "v: 16"
    assert update(1, 2, scale=3) == 25
    assert read() == "v: 25"
    assert other() == "v: 16"


@native_target
def test_native_generator_protocol_and_native_reducer(tmp_path):
    import operator
    from tgpkhot.loader import load_program

    getter = operator.attrgetter("real")

    async def gateway(scope, receive, send):
        def values():
            value = yield getter(scope["value"])
            try:
                yield value[1:3]
            finally:
                scope["closed"] = True

        return values()

    compiled = load_program(build_native_artifact(gateway, tmp_path / "gen.bin"))
    for fn in (gateway, compiled):
        state = {"value": 3.5}
        iterator = asyncio.run(fn(state, None, None))
        assert next(iterator) == 3.5
        assert iterator.send("abcd") == "bc"
        iterator.close()
        assert state["closed"]
        assert list(iterator) == []


@native_target
def test_native_context_protocol_and_host_imports(tmp_path):
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        from math import isfinite

        with scope["manager"] as number:
            if not isfinite(number):
                raise ValueError("nonfinite")
            return number
        return None

    class Manager:
        def __init__(self, value):
            self.value = value
            self.events = []

        def __enter__(self):
            return self.value

        def __exit__(self, kind, value, trace):
            self.events.append(kind)
            return kind is ValueError

    compiled = load_program(build_native_artifact(gateway, tmp_path / "context.bin"))
    for fn in (gateway, compiled):
        for number, expected, kind in [(2.0, 2.0, None), (float("inf"), None, ValueError)]:
            manager = Manager(number)
            assert asyncio.run(fn({"manager": manager}, None, None)) == expected
            assert manager.events == [kind]


@native_target
def test_native_host_callable_identity_and_live_thread(tmp_path):
    import _thread
    from tgpkhot.loader import load_program

    identify = _thread.get_ident

    async def gateway(scope, receive, send):
        return identify is _thread.get_ident, identify()

    compiled = load_program(build_native_artifact(gateway, tmp_path / "host.bin"))
    assert asyncio.run(compiled({}, None, None)) == (True, identify())


@native_target
def test_linked_namespace_and_annotated_nested_body(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    package = ModuleType("native_fixture_pkg")
    provider = ModuleType("native_fixture_pkg.provider")
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, provider.__name__, provider)

    def transform(value):
        return value + 1

    provider.transform = transform
    provider.bias = 7
    namespace = {"__name__": "native_fixture_pkg.consumer", "__package__": package.__name__,
                 "provider": provider}
    exec(compile(
        "async def gateway(scope, receive, send):\n"
        "    from .provider import transform, bias\n"
        "    from native_fixture_pkg.provider import transform as other\n"
        "    def apply(x: int = bias, *, y: int = 2) -> int:\n"
        "        return transform(x) + y\n"
        "    return apply, transform is other is provider.transform\n",
        "<constructed>", "exec", dont_inherit=True,
    ), namespace)
    binary = build_native_artifact(namespace["gateway"], tmp_path / "namespace.bin")
    monkeypatch.delitem(sys.modules, package.__name__)
    monkeypatch.delitem(sys.modules, provider.__name__)
    compiled = load_program(binary)
    fn, same = asyncio.run(compiled({}, None, None))
    assert same and fn() == 10 and fn(3, y=5) == 9
    assert fn.__annotations__ == {"x": int, "y": int, "return": int}
    assert fn.__defaults__ == (7,) and fn.__kwdefaults__ == {"y": 2}
    assert fn.__name__ == "apply" and fn.__module__ == namespace["__name__"]
    assert provider.__name__ not in sys.modules


@native_target
def test_native_immutable_state_and_descriptor_binding(tmp_path):
    from tgpkhot.loader import load_program

    class Values(tuple):
        pass

    values = Values(("a", "b", "c"))
    values.span = slice(1, 3)
    combine = ":".join
    real = int.real
    types = str | int

    async def gateway(scope, receive, send):
        return combine(values[values.span]), real.__get__(42), isinstance(scope, types), values

    compiled = load_program(build_native_artifact(gateway, tmp_path / "immutable.bin"))
    first = asyncio.run(compiled("test", None, None))
    assert first[:3] == ("b:c", 42, True)
    assert type(first[-1]).__name__ == "Values"
    assert first[-1].span == slice(1, 3)
    assert first[-1] is asyncio.run(compiled(42, None, None))[-1]


@native_target
def test_native_async_iteration_send_throw_and_close(tmp_path):
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        async def source():
            try:
                first = await receive()
                try:
                    extra = yield first
                    yield first + extra
                except ValueError:
                    yield -1
            finally:
                await send("cleanup")

        if scope["stream"]:
            return source()
        return [item async for item in scope["input"]]

    compiled = load_program(build_native_artifact(gateway, tmp_path / "async.bin"))

    async def exercise(fn):
        events = []

        async def receive():
            await asyncio.sleep(0)
            return 3

        async def send(event):
            await asyncio.sleep(0)
            events.append(event)

        stream = await fn({"stream": True}, receive, send)
        assert await anext(stream) == 3
        assert await stream.asend(4) == 7
        await stream.aclose()
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
        stream = await fn({"stream": True}, receive, send)
        assert await anext(stream) == 3
        assert await stream.athrow(ValueError("test")) == -1
        assert await fn({"stream": False, "input": stream}, receive, send) == []
        assert events == ["cleanup", "cleanup"]

        async def other():
            for item in (1, 2, 3):
                await asyncio.sleep(0)
                yield item

        assert await fn({"stream": False, "input": other()}, receive, send) == [1, 2, 3]

    asyncio.run(exercise(gateway))
    asyncio.run(exercise(compiled))


@native_target
def test_native_namespace_shared_by_imports_and_mutating_functions(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("counter_fixture")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        "count = 2\n"
        "def advance():\n"
        "    global count\n"
        "    count = count ** 2\n"
        "    return count\n",
        vars(module),
    )
    namespace = {"module": module}
    exec(
        "async def app(scope, receive, send):\n"
        "    from counter_fixture import count, advance\n"
        "    new = advance()\n"
        "    from counter_fixture import count as current\n"
        "    return count, new, current, module.count\n",
        namespace,
    )
    artifact = build_native_artifact(namespace["app"], tmp_path / "globals.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    compiled = load_program(artifact)
    assert asyncio.run(compiled({}, None, None)) == (2, 4, 4, 4)
    assert asyncio.run(compiled({}, None, None)) == (4, 16, 16, 16)
    assert module.count == 2


@native_target
def test_compiled_class_body_uses_prepared_namespace_and_cells(tmp_path):
    from tgpkhot.loader import load_program

    async def app(scope, receive, send):
        first, *middle, last = scope

        class Result:
            factor = first

            def calc(self, value=last):
                return value * __class__.factor

        return Result().calc(), middle, Result.__name__

    binary = build_native_artifact(app, tmp_path / "classes.bin")
    compiled = load_program(binary)
    for args in ([2, 3, 4, 5], [8, 9]):
        assert asyncio.run(compiled(args, None, None)) == asyncio.run(app(args, None, None))
    with pytest.raises(ValueError, match="not enough values"):
        asyncio.run(compiled([1], None, None))


@native_target
def test_native_metadata_identity_does_not_execute_code(tmp_path):
    from tgpkhot.loader import load_program

    key = compile("raise RuntimeError('metadata executed')", "<metadata>", "exec")
    lookup = {key: "source"}

    async def gateway(scope, receive, send):
        return key, lookup

    loaded = load_program(build_native_artifact(gateway, tmp_path / "metadata.bin"))
    code, table = asyncio.run(loaded({}, None, None))
    assert code is next(iter(table))
    assert table[key] == "source"
    assert code.co_code == key.co_code
    assert code.co_filename == key.co_filename
    assert code.co_exceptiontable == key.co_exceptiontable


@native_target
def test_compiled_startup_replaces_owned_resources_once(tmp_path):
    from tgpkhot.loader import load_program

    class Owner:
        __tgpkhot_startup__ = ("open_resources", ("primary", "secondary"))

        def __init__(self):
            self.primary = object()
            self.secondary = self.primary
            self.calls = 0

        def open_resources(self):
            if self.primary is not None or self.secondary is not None:
                raise RuntimeError("live resources copied")
            self.primary = []
            self.secondary = self.primary
            self.calls += 1

        async def __call__(self, scope, receive, send):
            self.primary.append(scope)
            return self.calls, self.secondary

    owner = Owner()
    binary = build_native_artifact(owner, tmp_path / "owned.bin")
    assert owner.calls == 0
    compiled = load_program(binary)
    assert asyncio.run(compiled(1, None, None)) == (1, [1])
    assert asyncio.run(compiled(2, None, None)) == (1, [1, 2])
    assert owner.calls == 0


@native_target
def test_startup_rejects_external_resource_alias(tmp_path):
    class Owner:
        __tgpkhot_startup__ = ("open", ("handle",))

        def open(self):
            self.handle = object()

        async def __call__(self, scope, receive, send):
            return self.handle is self.alias

    owner = Owner()
    owner.handle = owner.alias = object()
    with pytest.raises(ValueError, match="strong alias"):
        build_native_artifact(owner, tmp_path / "alias.bin")


@native_target
def test_compiled_resource_snapshot_round_trip(tmp_path):
    from tgpkhot.loader import load_program

    class Owner:
        __tgpkhot_startup__ = ("restore", ("live",), "snapshot")

        def snapshot(self):
            return bytes(self.live)

        def restore(self, data):
            self.live = bytearray(data)

        async def __call__(self, scope, receive, send):
            return bytes(self.live)

    owner = Owner()
    owner.live = bytearray(b"original")
    binary = build_native_artifact(owner, tmp_path / "snapshot.bin")
    owner.live.clear()
    assert asyncio.run(load_program(binary)({}, None, None)) == b"original"


@native_target
def test_compiled_context_defaults_and_iterator_position(tmp_path):
    from contextvars import ContextVar
    from itertools import count
    from tgpkhot.loader import load_program

    current = ContextVar("current", default=[])
    missing = ContextVar("missing")
    sequence = count(2, 3)
    next(sequence)
    allocate = object.__new__

    async def gateway(scope, receive, send):
        current.get().append(next(sequence))
        return current.get(), missing.get(None), type(allocate(object)) is object

    token = current.set(["build task"])
    try:
        binary = build_native_artifact(gateway, tmp_path / "context.bin")
    finally:
        current.reset(token)
    compiled = load_program(binary)
    assert asyncio.run(compiled({}, None, None)) == ([5], None, True)
    assert asyncio.run(compiled({}, None, None)) == ([5, 8], None, True)
    assert next(sequence) == 5
    assert current.get() == []


@native_target
def test_projected_import_and_missing_name_at_runtime(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("projected_api")
    module.offset = 12
    module.unrelated = 1j
    monkeypatch.setitem(sys.modules, module.__name__, module)
    namespace = {}
    exec("async def gateway(scope, receive, send):\n"
         "    import projected_api as api\n"
         "    try: return missing_optional_name\n"
         "    except NameError: return api.offset\n", namespace)
    binary = build_native_artifact(namespace["gateway"], tmp_path / "projected.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    assert asyncio.run(load_program(binary)({}, None, None)) == 12


@native_target
def test_branch_specialization_preserves_call_effects(tmp_path):
    from tgpkhot.loader import load_program

    namespace = {}
    exec("seen = []\n"
         "def enabled(): seen.append(1); return False\n"
         "async def gateway(scope, receive, send):\n"
         "    if enabled(): return eval(scope)\n"
         "    return len(seen)", namespace)
    binary = build_native_artifact(namespace["gateway"], tmp_path / "branches.bin")
    assert namespace["seen"] == []
    app = load_program(binary)
    assert asyncio.run(app({}, None, None)) == 1
    assert asyncio.run(app({}, None, None)) == 2


@native_target
def test_runtime_owned_reference_and_view_type(tmp_path):
    from abc import abstractmethod
    from tgpkhot.loader import load_program

    weak = ref(abstractmethod)
    descriptor = type({}.values()).__len__

    async def run(scope, receive, send):
        return weak().__name__, descriptor(scope.values())

    artifact = build_native_artifact(run, tmp_path / "views.bin")
    assert asyncio.run(load_program(artifact)({"a": 1}, None, None)) == ("abstractmethod", 1)


@native_target
def test_native_frame_and_constant_generated_bodies(tmp_path):
    from tgpkhot.loader import load_program

    namespace = {"scale": 4}
    exec("async def gateway(scope, receive, send):\n"
         "    n = scope['n']\n"
         "    values = []\n"
         "    exec('values.append(n + 1)')\n"
         "    return eval('n * scale'), values, locals()['n'], globals()['scale']", namespace)
    artifact = build_native_artifact(namespace["gateway"], tmp_path / "frame.bin")
    app = load_program(artifact)
    for n in (2, 9):
        assert asyncio.run(app({"n": n}, None, None)) == (n * 4, [n + 1], n, 4)


@native_target
def test_native_zero_argument_super(tmp_path):
    from tgpkhot.loader import load_program

    class Parent:
        def read(self):
            return 7

    class Child(Parent):
        async def __call__(self, scope, receive, send):
            upstream = super()
            return upstream.read()

    artifact = build_native_artifact(Child(), tmp_path / "super.bin")
    assert asyncio.run(load_program(artifact)({}, None, None)) == 7


@native_target
def test_payload_compaction_retains_identity_and_file_contents(tmp_path):
    import json
    from tgpkhot.loader import load_program

    source = tmp_path / "blob"
    first = bytes(range(256)) * 256
    second = bytes(bytearray(first))
    source.write_bytes(first)

    async def gateway(scope, receive, send):
        return first is second, first == second == source.read_bytes(), len(first)

    report = tmp_path / "report.json"
    artifact = build_native_artifact(gateway, tmp_path / "data.bin", resources=(source,), discovery_report=report)
    source.unlink()
    metrics = json.loads(report.read_text())["native_preflight"]["analysis"]
    assert metrics["stored_bytes"] < metrics["payload_bytes"]
    assert metrics["shared_bytes"] >= len(first) * 2
    assert asyncio.run(load_program(artifact)({}, None, None)) == (False, True, len(first))


@native_target
def test_compile_as_data_keeps_lexical_flags_and_does_not_evaluate(tmp_path):
    from tgpkhot.loader import load_program

    ns = {}
    exec("from __future__ import annotations\n"
         "async def gateway(scope, receive, send):\n"
         "    return compile('x: Undefined\\nraise AssertionError', 'generated.py', 'exec')\n", ns)
    gateway = ns["gateway"]
    app = load_program(build_native_artifact(gateway, tmp_path / "compile-data.bin"))
    code = asyncio.run(app(None, None, None))
    expected = asyncio.run(gateway(None, None, None))
    assert code == expected and code.co_flags == expected.co_flags
    assert code is not asyncio.run(app(None, None, None))


@native_target
def test_compile_data_does_not_authorize_generated_execution(tmp_path):
    import json

    async def gateway(scope, receive, send):
        compiled = compile(scope, "act.py", "exec")
        exec(compiled, {})

    report = tmp_path / "blocked.json"
    with pytest.raises(ValueError, match="unlinked global 'compile'"):
        build_native_artifact(gateway, tmp_path / "blocked.bin", discovery_report=report)
    preflight = json.loads(report.read_text())["native_preflight"]
    assert preflight["blocker_counts"] == {"lowering": 2}
    assert {x["detail"].split()[-1] for x in preflight["blockers"]} == {"'exec'", "'compile'"}
    assert preflight["analysis"]["ordered_startup_slots"] > 0
    sites = {x["site"]["name"]: x["site"] for x in preflight["blockers"]}
    assert sites["compile"]["inputs"][0] == {"kind": "parameter", "name": "scope"}
    assert sites["exec"]["inputs"][0]["name"] == "compiled"
    assert not (tmp_path / "blocked.bin").exists()


@native_target
def test_compile_and_evaluate_closed_targets_without_runtime_compilation(tmp_path, monkeypatch):
    import builtins
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        if scope:
            text = "scope + 1"
        else:
            text = "scope - 2"
        return eval(compile(text, "formula.py", "eval"))

    app = load_program(build_native_artifact(gateway, tmp_path / "formula.bin"))

    def unexpected(*args, **kwargs):
        raise AssertionError("runtime generated Python")

    async def check():
        with monkeypatch.context() as patch:
            patch.setattr(builtins, "compile", unexpected)
            patch.setattr(builtins, "eval", unexpected)
            return await app(10, None, None), await app(0, None, None)

    assert asyncio.run(check()) == (11, -2)


@native_target
def test_bounded_strings_cross_calls_before_import_and_compile(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    for suffix, number in (("left", 10), ("right", 20)):
        module = ModuleType("source_" + suffix)
        module.n = number
        monkeypatch.setitem(sys.modules, module.__name__, module)
    ns = {}
    exec("def make_name(key): return 'source_%s' % key\n"
         "def formula(key): return f'n + len(\"{key}\")'\n"
         "async def gateway(scope, receive, send):\n"
         "    if scope: key = 'left'\n"
         "    else: key = 'right'\n"
         "    name = make_name(key)\n"
         "    n = __import__(name).n\n"
         "    source = formula(key)\n"
         "    return eval(compile(source, 'expression', 'eval'))\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "variants.bin")
    monkeypatch.delitem(sys.modules, "source_left")
    monkeypatch.delitem(sys.modules, "source_right")
    app = load_program(target)
    assert asyncio.run(app(True, None, None)) == 14
    assert asyncio.run(app(False, None, None)) == 25


@native_target
def test_private_service_in_closure_keeps_writes_and_handlers(tmp_path):
    from tgpkhot.loader import load_program

    class Repository:
        def configure(self, text):
            exec(text)

        def read(self, key):
            self.count += 1
            return self.rows[key]

    repo = Repository()
    repo.count = 0
    repo.rows = {"x": 42}

    async def gateway(scope, receive, send):
        try:
            return repo.read(scope), repo.count
        except KeyError:
            return None, repo.count

    app = load_program(build_native_artifact(gateway, tmp_path / "private.bin"))
    assert asyncio.run(app("missing", None, None)) == (None, 1)
    assert asyncio.run(app("x", None, None)) == (42, 2)
    assert repo.count == 0


@native_target
def test_receiver_argument_proofs_prune_build_method_and_preserve_mutation(tmp_path):
    from tgpkhot.loader import load_program

    ns = {"__name__": "private_service_fixture"}
    exec("class Service:\n"
         "    def configure(self, source): exec(source)\n"
         "    def read(self): return 42\n"
         "def select(repo, *, mode):\n"
         "    calls.append(mode)\n"
         "    if mode == 'serve': return repo.read()\n"
         "    return repo.configure(mode)\n"
         "service = Service()\n"
         "calls = []\n"
         "async def gateway(scope, receive, send):\n"
         "    return select(service, mode='serve'), tuple(calls)", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "receiver-mode.bin")
    app = load_program(target)
    assert asyncio.run(app(None, None, None)) == (42, ("serve",))
    assert asyncio.run(app(None, None, None)) == (42, ("serve", "serve"))
    assert not ns["calls"]


@native_target
def test_unbounded_generated_source_fails_closed(tmp_path):
    async def gateway(scope, receive, send):
        return eval(scope["expression"])

    target = tmp_path / "dynamic.bin"
    with pytest.raises(ValueError, match="unlinked global 'eval'"):
        build_native_artifact(gateway, target)
    assert not target.exists()


@native_target
def test_specialized_call_variants_preserve_argument_and_effects(tmp_path):
    import json
    from tgpkhot.loader import load_program

    namespace = {}
    exec("calls = []\n"
         "def choose(mode, value):\n"
         "    calls.append(mode)\n"
         "    if mode == 'a': return value + 1\n"
         "    if mode == 'b': return value - 1\n"
         "    return eval(value)\n"
         "async def gateway(scope, receive, send):\n"
         "    return choose('a', scope), choose('b', int(scope)), choose('a', scope), calls", namespace)
    report = tmp_path / "variants.json"
    target = build_native_artifact(namespace["gateway"], tmp_path / "variants.bin", discovery_report=report)
    assert namespace["calls"] == []
    assert json.loads(report.read_text())["native_preflight"]["analysis"]["specialized_calls"] == 2
    assert asyncio.run(load_program(target)(5, None, None)) == (6, 4, 6, ["a", "b", "a"])


@native_target
def test_closed_receiver_preserves_writes_and_omits_build_only_state(tmp_path):
    import json
    from tgpkhot.loader import load_program

    class Counter:
        def __init__(self):
            self.unused = 1j
            self.n = 2

        def generate(self, text):
            return eval(text)

        def step(self):
            self.n += 1
            return self.n

        async def __call__(self, scope, receive, send):
            return self.step()

    original = Counter()
    report = tmp_path / "closed.json"
    artifact = build_native_artifact(original, tmp_path / "closed.bin", discovery_report=report)
    facts = json.loads(report.read_text())["inventory"]["reachability"]["behavior"]
    assert facts["omitted_methods"] == 2 and facts["omitted_fields"] == 1
    compiled = load_program(artifact)
    for expected in (3, 4):
        assert asyncio.run(compiled({}, None, None)) == expected
        assert asyncio.run(original({}, None, None)) == expected


@native_target
def test_escaping_receiver_keeps_dynamically_selected_methods(tmp_path):
    from tgpkhot.loader import load_program

    class Router:
        def first(self):
            return 7

        def second(self):
            return 9

        async def __call__(self, scope, receive, send):
            return getattr(self, scope)()

    compiled = load_program(build_native_artifact(Router(), tmp_path / "dynamic.bin"))
    assert asyncio.run(compiled("first", None, None)) == 7
    assert asyncio.run(compiled("second", None, None)) == 9


@native_target
def test_linked_import_from_proven_local_and_compiled_expression(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("expression_provider")
    exec("def scale(value): return value * 3", vars(provider))
    monkeypatch.setitem(sys.modules, provider.__name__, provider)
    namespace = {}
    exec("def run(expression, n): return eval(expression)\n"
         "def helper(x): return x + 1\n"
         "async def gateway(scope, receive, send):\n"
         "    prefix = 'expression_'\n"
         "    name = prefix + 'provider'\n"
         "    module = __import__(name)\n"
         "    n = module.scale(scope)\n"
         "    result = run('n * 2', n)\n"
         "    source = 'helper(result)'\n"
         "    return eval(source)", namespace)
    binary = build_native_artifact(namespace["gateway"], tmp_path / "expression.bin")
    monkeypatch.delitem(sys.modules, provider.__name__)
    assert asyncio.run(load_program(binary)(7, None, None)) == 43


@native_target
def test_conflicting_dynamic_targets_remain_unresolved(tmp_path):
    async def gateway(scope, receive, send):
        if scope:
            name = "one"
        else:
            name = "two"
        return __import__(name).run()

    with pytest.raises(ValueError, match="__import__"):
        build_native_artifact(gateway, tmp_path / "dynamic-target.bin")


@native_target
def test_finite_import_dispatch_without_source_modules(tmp_path, monkeypatch):
    import json
    from types import ModuleType
    from tgpkhot.loader import load_program

    names = ("left_plugin", "right_plugin")
    for name, factor in zip(names, (2, 5)):
        module = ModuleType(name)
        module.factor = factor
        exec("def run(value): return value * factor", vars(module))
        monkeypatch.setitem(sys.modules, name, module)

    async def gateway(scope, receive, send):
        if scope["left"]:
            name = "left_plugin"
        else:
            name = "right_plugin"
        return __import__(name).run(scope["value"])

    report = tmp_path / "plugins.json"
    binary = build_native_artifact(gateway, tmp_path / "plugins.bin", discovery_report=report)
    assert json.loads(report.read_text())["native_preflight"]["analysis"]["bounded_imports"] == 1
    for name in names:
        monkeypatch.delitem(sys.modules, name)
    compiled = load_program(binary)
    for left, expected in ((True, 6), (False, 15)):
        assert asyncio.run(compiled({"left": left, "value": 3}, None, None)) == expected


@native_target
def test_inherited_receiver_override_and_property_preserve_state(tmp_path):
    from tgpkhot.loader import load_program

    class Base:
        def read(self):
            return eval(self.text)

        @property
        def payload(self):
            return self.read()

        async def __call__(self, scope, receive, send):
            return self.payload

    class Derived(Base):
        def read(self):
            self.calls += 1
            return self.calls

    app = Derived()
    app.calls = 3
    compiled = load_program(build_native_artifact(app, tmp_path / "derived.bin"))
    assert asyncio.run(compiled({}, None, None)) == 4
    assert asyncio.run(compiled({}, None, None)) == 5


@native_target
def test_native_interprocedural_receiver_aliases(tmp_path):
    from tgpkhot.loader import load_program
    import json

    namespace = {"__name__": "alias_example"}
    exec("def advance(step, receiver):\n"
         "    local = receiver\n"
         "    local.count += step\n"
         "    return local.value()\n"
         "class Service:\n"
         "    def value(self): return self.count\n"
         "    def unused(self, expr): return eval(expr)\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        alias = self\n"
         "        return advance(scope, alias), self.callback()", namespace)
    service = namespace["Service"]()
    service.count = 0

    def read():
        return service.value()

    service.callback = read
    report = tmp_path / "aliases.json"
    target = build_native_artifact(service, tmp_path / "aliases.bin", discovery_report=report)
    behavior = json.loads(report.read_text())["inventory"]["reachability"]["behavior"]
    assert behavior["omitted_methods"] == 1
    flow, = behavior["alias_flow"].values()
    assert flow["closure_functions"] == 1
    assert not flow["escapes"]
    compiled = load_program(target)
    for n in [2, 5, -1]:
        assert asyncio.run(compiled(n, None, None)) == asyncio.run(service(n, None, None))


@native_target
def test_native_keyword_and_return_aliases(tmp_path):
    import json
    from tgpkhot.loader import load_program

    ns = {"__name__": "nested_receiver"}
    exec("def keyword(*, context): return context\n"
         "def forward(obj): return keyword(context=obj)\n"
         "class App:\n"
         "    @property\n"
         "    def parent(self): return self\n"
         "    def build(self, source): return eval(source)\n"
         "    def read(self): return self.counter\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        alias = forward(self.parent)\n"
         "        alias.counter += scope\n"
         "        return self.read()", ns)
    original = ns["App"]()
    original.counter = 7
    report = tmp_path / "returns.json"
    artifact = build_native_artifact(original, tmp_path / "returns.bin", discovery_report=report)
    flow, = json.loads(report.read_text())["inventory"]["reachability"]["behavior"]["alias_flow"].values()
    assert flow["return_aliases"] == 3 and not flow["escapes"]
    loaded = load_program(artifact)
    for step in (2, 4):
        assert asyncio.run(loaded(step, None, None)) == asyncio.run(original(step, None, None))


@native_target
def test_native_heap_aliases_share_mutation_and_omit_unreachable_code(tmp_path):
    import json
    from tgpkhot.loader import load_program

    ns = {"__name__": "alias_carriers"}
    exec("class Box: pass\n"
         "def bundle(*args, **kw): return {'owners': [args[1], kw['right']]}\n"
         "class Service:\n"
         "    def read(self): return self.n\n"
         "    def unused(self, text): return eval(text)\n"
         "    async def __call__(self, scope, receive, send):\n"
         "        alias = self.box.refs['owner'][0]\n"
         "        bag = bundle(scope, alias, right=self)\n"
         "        bag['owners'][0].n += scope\n"
         "        return bag['owners'][1].read()", ns)
    original = ns["Service"]()
    original.box = ns["Box"]()
    original.box.refs = {"owner": (original,)}
    original.n = 3
    report = tmp_path / "heap.json"
    binary = build_native_artifact(original, tmp_path / "heap.bin", discovery_report=report)
    behavior = json.loads(report.read_text())["inventory"]["reachability"]["behavior"]
    assert behavior["omitted_methods"] == 1
    flow, = behavior["alias_flow"].values()
    assert flow["captured_paths"] and flow["heap_sites"] and not flow["escapes"]
    compiled = load_program(binary)
    for n in (2, -1, 8):
        assert asyncio.run(compiled(n, None, None)) == asyncio.run(original(n, None, None))


@native_target
def test_published_receiver_is_observable_after_compiled_request(tmp_path):
    from tgpkhot.loader import load_program

    class Carrier:
        def __call__(self, target):
            target["owner"] = self.owner

    class Service:
        def externally_used(self):
            return self.n

        async def __call__(self, scope, receive, send):
            self.carrier(scope)
            self.n += 1

    app = Service()
    app.n = 0
    app.carrier = Carrier()
    app.carrier.owner = app
    loaded = load_program(build_native_artifact(app, tmp_path / "publication.bin"))
    first, second = {}, {}
    asyncio.run(loaded(first, None, None))
    asyncio.run(loaded(second, None, None))
    assert first["owner"] is second["owner"]
    assert first["owner"].externally_used() == 2


@native_target
def test_native_module_weak_owner_and_global_get(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("owned_state_fixture")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec("class State: pass\n"
         "owner = State()\n"
         "owner.answer = 41\n"
         "offset = 1\n"
         "async def gateway(scope, receive, send):\n"
         "    global offset\n"
         "    offset += 1\n"
         "    return handle().answer + globals().get('offset', 0)\n", vars(module))
    module.handle = ref(module.owner)
    artifact = build_native_artifact(module.gateway, tmp_path / "owned.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    app = load_program(artifact)
    assert asyncio.run(app({}, None, None)) == 43
    assert asyncio.run(app({}, None, None)) == 44


@native_target
def test_native_cache_policy_and_state_guard(tmp_path):
    from functools import lru_cache
    from tgpkhot.loader import load_program

    calls = []

    @lru_cache(maxsize=2, typed=True)
    def cached(x):
        calls.append(x)
        return len(calls)

    async def gateway(scope, receive, send):
        return cached(1), cached(1.0), cached(1), cached.cache_info().hits

    artifact = build_native_artifact(gateway, tmp_path / "cached.bin")
    assert not calls
    app = load_program(artifact)
    assert asyncio.run(app({}, None, None)) == (1, 2, 1, 1)
    assert asyncio.run(app({}, None, None)) == (1, 2, 1, 4)
    cached(1)
    restored = load_program(build_native_artifact(gateway, tmp_path / "populated.bin"))
    assert asyncio.run(restored({}, None, None)) == (1, 2, 1, 2)
    assert calls == [1]


@native_target
def test_native_constructor_without_state_and_wide_super(tmp_path):
    from datetime import timedelta, timezone
    from tgpkhot.loader import load_program

    zone = timezone(timedelta(minutes=90), "east")
    namespace = {"zone": zone, "__name__": "wide_operands"}
    padding = "".join(f"        scope.x{i}\n" for i in range(140))
    exec("class Base:\n"
         "    def read(self): return zone.utcoffset(None).total_seconds()\n"
         "class Child(Base):\n"
         "    async def __call__(self, scope, receive, send):\n"
         "      if scope:\n" + padding +
         "      return super().read()\n", namespace)
    artifact = build_native_artifact(namespace["Child"](), tmp_path / "wide.bin")
    assert asyncio.run(load_program(artifact)({}, None, None)) == 5400


@native_target
def test_private_native_descriptor_from_extension_registration(tmp_path):
    from pathlib import Path
    import tgpkhot

    mapping = pytest.importorskip("rpds").HashTrieMap
    view = type(mapping().keys())
    descriptor = view.__len__

    async def gateway(scope, receive, send):
        return descriptor(mapping({"first": 1, "second": 2}).keys())

    artifact = build_native_artifact(gateway, tmp_path / "views.bin")
    subprocess.run([sys.executable, "-I", "-S", "-c", """
import asyncio, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tgpkhot.loader import load_program
app = load_program(Path(sys.argv[2]))
assert asyncio.run(app({}, None, None)) == 2
""", str(Path(tgpkhot.__file__).parent.parent), str(artifact)], check=True)


@native_target
def test_nested_module_alias_reads_mutable_leaf(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    parent = ModuleType("nested_fixture")
    child = parent.child = ModuleType("nested_fixture.child")
    monkeypatch.setitem(sys.modules, parent.__name__, parent)
    monkeypatch.setitem(sys.modules, child.__name__, child)
    exec("n = 0\ndef bump():\n    global n\n    n += 1", vars(child))
    ns = {"root": parent}
    exec("async def gateway(scope, receive, send):\n"
         "    root.child.bump()\n"
         "    return root.child.n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "nested.bin")
    monkeypatch.delitem(sys.modules, parent.__name__)
    monkeypatch.delitem(sys.modules, child.__name__)
    app = load_program(artifact)
    assert asyncio.run(app({}, None, None)) == 1
    assert asyncio.run(app({}, None, None)) == 2


@native_target
def test_finite_generated_bodies_are_compiled_without_replay(tmp_path, monkeypatch):
    import builtins
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        n = scope["n"]  # noqa: F841 - read by the compiled expressions below
        if scope["add"]:
            expression = "n + 2"
            statement = "values.append(n)"
        else:
            expression = "n * 3"
            statement = "values.append(-n)"
        values = []
        exec(statement)
        return eval(expression), values

    artifact = build_native_artifact(gateway, tmp_path / "finite.bin")
    app = load_program(artifact)

    def forbidden(*args, **kwargs):
        raise AssertionError("runtime code evaluation")

    async def verify():
        with monkeypatch.context() as patch:
            patch.setattr(builtins, "eval", forbidden)
            patch.setattr(builtins, "exec", forbidden)
            patch.setattr(builtins, "compile", forbidden)
            first = await app({"add": True, "n": 5}, None, None)
            second = await app({"add": False, "n": 5}, None, None)
        assert first == (7, [5])
        assert second == (15, [-5])

    asyncio.run(verify())


@native_target
def test_import_aliases_share_one_linked_namespace(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    parent = ModuleType("namespace_fixture")
    parent.__path__ = []
    child = parent.child = ModuleType("namespace_fixture.child")
    monkeypatch.setitem(sys.modules, parent.__name__, parent)
    monkeypatch.setitem(sys.modules, child.__name__, child)
    exec("n = 3\ndef bump():\n    global n\n    n += 1", vars(child))
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    import namespace_fixture.child as left\n"
         "    from namespace_fixture import child as right\n"
         "    left.bump()\n"
         "    return right.n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "alias.bin")
    monkeypatch.delitem(sys.modules, parent.__name__)
    monkeypatch.delitem(sys.modules, child.__name__)
    app = load_program(artifact)
    assert asyncio.run(app({}, None, None)) == 4
    assert asyncio.run(app({}, None, None)) == 5


@native_target
def test_literal_host_import_preserves_top_level_package(tmp_path):
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        return __import__("math").ceil(scope["n"]), __import__("json.encoder").__name__

    artifact = build_native_artifact(gateway, tmp_path / "host.bin")
    assert asyncio.run(load_program(artifact)({"n": 2.5}, None, None)) == (3, "json")


@native_target
def test_weak_owner_released_after_last_native_alias(tmp_path, monkeypatch):
    from types import ModuleType
    from collections import deque
    from tgpkhot.loader import load_program

    class Target:
        pass

    module = ModuleType("shared_weak_owner")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    module.bucket = deque([Target()])
    module.events = []
    exec("def expired(handle): events.append(handle() is None)\n"
         "async def gateway(scope, receive, send):\n"
         "    if scope['drop']:\n"
         "        bucket.clear()\n"
         "    return handle() is not None, list(events)\n", vars(module))
    module.handle = ref(module.bucket[0], module.expired)
    artifact = build_native_artifact(module.gateway, tmp_path / "weak.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    app = load_program(artifact)
    assert asyncio.run(app({"drop": False}, None, None)) == (True, [])
    assert asyncio.run(app({"drop": True}, None, None)) == (False, [True])
    assert asyncio.run(app({"drop": True}, None, None)) == (False, [True])
    assert module.handle() is not None and not module.events


@native_target
def test_weak_carrier_owned_only_by_module(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    class Target:
        pass

    module = ModuleType("indirect_weak_owner")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    module.registry = {"items": [Target()]}
    module.handle = ref(module.registry["items"][0])
    exec("async def gateway(scope, receive, send): return handle() is not None", vars(module))
    artifact = build_native_artifact(module.gateway, tmp_path / "hidden.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    assert asyncio.run(load_program(artifact)({}, None, None))
    external = Target()
    module.handle = ref(external)
    with pytest.raises(ValueError, match="weak reference has no live target"):
        build_native_artifact(module.gateway, tmp_path / "dangling.bin")


@native_target
def test_native_weak_relocation_uses_restored_resource(tmp_path):
    from tgpkhot.loader import load_program
    from collections import deque

    class Resource:
        pass

    class Provider:
        __tgpkhot_startup__ = ("open", ("resource",))

        def open(self):
            resource = Resource()
            def callback():
                return 42
            resource.callbacks = deque([callback])
            self.resource = resource

    provider = Provider()
    provider.open()
    handle = ref(provider.resource)
    child = ref(provider.resource.callbacks[0])
    registry = {child: "linked"}

    async def gateway(scope, receive, send):
        if scope["drop"]:
            provider.resource.callbacks.clear()
            return child() is None
        return (handle() is provider.resource, child() is provider.resource.callbacks[0],
                child()(), registry[child])

    artifact = build_native_artifact(gateway, tmp_path / "weak-resource.bin")
    app = load_program(artifact)
    assert asyncio.run(app({"drop": False}, None, None)) == (True, True, 42, "linked")
    assert asyncio.run(app({"drop": True}, None, None))
    assert child() is not None


@native_target
@pytest.mark.parametrize("changed", [False, True])
def test_native_missing_restored_weak_target_fails_startup(tmp_path, changed):
    from tgpkhot.loader import load_program

    class Resource:
        pass

    class Other:
        pass

    class Provider:
        __tgpkhot_startup__ = ("open", ("resource",))

        def open(self):
            self.resource = Resource()
            if changed:
                self.resource.item = Other()

    provider = Provider()
    provider.open()
    provider.resource.item = Resource()
    handle = ref(provider.resource.item)

    async def gateway(scope, receive, send):
        return provider.resource, handle()

    artifact = build_native_artifact(gateway, tmp_path / "missing.bin")
    with pytest.raises(TypeError if changed else KeyError, match="startup weak target changed" if changed else "item"):
        load_program(artifact)


@native_target
def test_import_unit_runs_native_body_once_and_retries_failure(tmp_path, monkeypatch):
    import builtins
    import os
    import json
    from tgpkhot.loader import load_program

    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("TGPKHOT_IMPORT_TRACE", "")
    source = tmp_path / "delayed_import_fixture.py"
    source.write_text(
        "import os\n"
        "os.environ['TGPKHOT_IMPORT_TRACE'] += 'x'\n"
        "if os.environ['TGPKHOT_IMPORT_TRACE'] == 'x': raise ValueError('first')\n"
        "count = 2\n"
        "def advance():\n"
        "    global count\n"
        "    count += 1\n"
        "    return count\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    try:\n"
         "        from delayed_import_fixture import advance\n"
         "    except ValueError as exc:\n"
         "        return str(exc)\n"
         "    result = advance()\n"
         "    import delayed_import_fixture as other\n"
         "    return result, other.count\n", ns)
    report = tmp_path / "lazy.json"
    artifact = build_native_artifact(ns["gateway"], tmp_path / "lazy.bin", discovery_report=report)
    assert json.loads(report.read_text())["native_preflight"]["analysis"]["native_module_initializers"] == 1
    source.unlink()
    app = load_program(artifact)
    assert os.environ["TGPKHOT_IMPORT_TRACE"] == ""

    def forbidden(*args, **kwargs):
        raise AssertionError("runtime Python replay")

    async def verify():
        with monkeypatch.context() as patch:
            for name in ("eval", "exec", "compile"):
                patch.setattr(builtins, name, forbidden)
            assert await app({}, None, None) == "first"
            assert await app({}, None, None) == (3, 3)
            assert await app({}, None, None) == (4, 4)
    asyncio.run(verify())
    assert os.environ["TGPKHOT_IMPORT_TRACE"] == "xx"
    assert "delayed_import_fixture" not in sys.modules


@native_target
def test_existing_module_attribute_does_not_invoke_lazy_hook(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("with_lazy_hook")
    module.n = 7
    def forbidden(name):
        raise AssertionError(name)
    module.__getattr__ = forbidden
    monkeypatch.setitem(sys.modules, module.__name__, module)
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    import with_lazy_hook as alias\n"
         "    return alias.n\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "present.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    assert asyncio.run(load_program(artifact)({}, None, None)) == 7


@native_target
def test_native_package_and_annotations_are_linked_without_importing_source(tmp_path, monkeypatch):
    from tgpkhot.loader import load_program
    from types import ModuleType

    external = ModuleType("capture_fixture")
    external.offset = 11
    monkeypatch.setitem(sys.modules, external.__name__, external)
    monkeypatch.syspath_prepend(str(tmp_path))
    package = tmp_path / "deferred_package"
    package.mkdir()
    (package / "__init__.py").write_text("base = 6\n")
    (package / "child.py").write_text(
        "from capture_fixture import offset\n"
        "n: int = offset\n"
        "temporary = 10\n"
        "del temporary\n"
        "class Handler:\n"
        "    value: int = n\n"
        "def apply(x): return Handler.value + x, __annotations__['n'] is int, __package__\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from deferred_package import child, base\n"
         "    return child.apply(base)\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "package.bin")
    assert "deferred_package" not in sys.modules
    monkeypatch.delitem(sys.modules, external.__name__)
    (package / "child.py").unlink()
    (package / "__init__.py").unlink()
    assert asyncio.run(load_program(artifact)({}, None, None)) == (17, True, "deferred_package")


@native_target
def test_missing_import_raises_at_original_handler(tmp_path, monkeypatch):
    from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
    from tgpkhot.loader import load_program

    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    try:\n"
         "        import absent_native_unit_fixture\n"
         "    except ModuleNotFoundError as exc:\n"
         "        return exc.name, str(exc)\n", ns)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "meta_path", [BuiltinImporter, FrozenImporter, PathFinder])
        artifact = build_native_artifact(ns["gateway"], tmp_path / "missing-import.bin")
    assert asyncio.run(load_program(artifact)({}, None, None)) == (
        "absent_native_unit_fixture", "No module named 'absent_native_unit_fixture'")


@native_target
def test_globals_subscript_mutations_are_shared_with_compiled_readers(tmp_path):
    from tgpkhot.loader import load_program

    ns = {"value": 3}
    exec("def read(): return value\n"
         "async def gateway(scope, receive, send):\n"
         "    prior = read()\n"
         "    key = scope['key']\n"
         "    globals()[key] = scope['value']\n"
         "    return prior, read()\n", ns)
    app = load_program(build_native_artifact(ns["gateway"], tmp_path / "mutate.bin"))
    assert asyncio.run(app({"key": "value", "value": 9}, None, None)) == (3, 9)
    assert asyncio.run(app({"key": "other", "value": 12}, None, None)) == (9, 9)
    assert ns["value"] == 3


@native_target
def test_native_module_globals_and_explicit_wildcard_alias(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("canonical_provider")
    provider.__all__ = ["_included", "n"]
    provider._included, provider.n, provider.unlisted = 4, 5, 6
    for name in ("canonical_provider", "alias_provider"):
        monkeypatch.setitem(sys.modules, name, provider)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = tmp_path / "public_fixture.py"
    source.write_text(
        "from alias_provider import *\n"
        "answer = _included + n\n"
        "del globals()['n']\n"
        "def result(): return answer, 'n' in globals(), 'unlisted' in globals()\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from public_fixture import result\n"
         "    return result()\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "wild.bin")
    source.unlink()
    monkeypatch.delitem(sys.modules, "canonical_provider")
    monkeypatch.delitem(sys.modules, "alias_provider")
    assert asyncio.run(load_program(artifact)({}, None, None)) == (9, False, False)


@native_target
def test_deferred_wildcard_uses_initialized_exports(tmp_path, monkeypatch):
    from tgpkhot.loader import load_program

    monkeypatch.syspath_prepend(str(tmp_path))
    provider = tmp_path / "late_provider.py"
    consumer = tmp_path / "late_consumer.py"
    provider.write_text("value = 4\nother = 7\n__all__ = ['val' + 'ue']\n")
    consumer.write_text(
        "from late_provider import *\n"
        "def read(): return value, 'other' in globals()\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from late_consumer import read\n"
         "    return read()\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "late.bin")
    provider.unlink()
    consumer.unlink()
    assert asyncio.run(load_program(artifact)({}, None, None)) == (4, False)


@native_target
def test_lazy_from_import_runs_native_hook_only_on_access(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("lazy_provider")
    monkeypatch.setitem(sys.modules, provider.__name__, provider)
    exec("calls = []\n"
         "def __getattr__(name):\n"
         "    if name != 'answer': raise AttributeError(name)\n"
         "    calls.append(name)\n"
         "    return len(calls)\n", vars(provider))
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from lazy_provider import answer\n"
         "    try: from lazy_provider import missing\n"
         "    except ImportError: return answer\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "lazy.bin")
    assert provider.calls == []
    monkeypatch.delitem(sys.modules, provider.__name__)
    app = load_program(artifact)
    assert asyncio.run(app({}, None, None)) == 1
    assert asyncio.run(app({}, None, None)) == 2


@native_target
def test_module_projection_after_paired_load(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("paired_provider")
    provider.kind = dict
    provider.unused = sys
    monkeypatch.setitem(sys.modules, provider.__name__, provider)
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    import paired_provider as alias\n"
         "    return isinstance(scope, alias.kind)\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "paired.bin")
    monkeypatch.delitem(sys.modules, provider.__name__)
    assert asyncio.run(load_program(artifact)({}, None, None)) is True


@native_target
def test_compiled_child_of_captured_package(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from types import ModuleType
    from tgpkhot.loader import load_program

    parent = ModuleType("linked_parent")
    parent.__path__ = [str(tmp_path)]
    parent.base = 12
    monkeypatch.setitem(sys.modules, parent.__name__, parent)
    source = tmp_path / "child.py"
    source.write_text(
        "import time\n"
        "time.sleep(0.05)\n"
        "token = object()\n"
        "def result(): return token, __file__\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from linked_parent import base, child\n"
         "    return base, child.result()\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "child.bin")
    assert not hasattr(parent, "child")
    source.unlink()
    monkeypatch.delitem(sys.modules, parent.__name__)
    app = load_program(artifact)
    with ThreadPoolExecutor(2) as executor:
        first, second = executor.map(lambda _: asyncio.run(app({}, None, None)), range(2))
    assert first[0] == 12
    assert first[1][1] == str(source)
    assert first[1][0] is second[1][0]


@native_target
def test_missing_member_of_plain_module_raises_import_error(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    monkeypatch.setitem(sys.modules, "empty_source", ModuleType("empty_source"))
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    try: from empty_source import missing\n"
         "    except ImportError: return True\n", ns)
    artifact = build_native_artifact(ns["gateway"], tmp_path / "absent.bin")
    monkeypatch.delitem(sys.modules, "empty_source")
    assert asyncio.run(load_program(artifact)({}, None, None)) is True


@native_target
def test_finite_formatted_fromlist_imports_are_linked(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    for suffix, field, value in (("red", "small", 3), ("blue", "large", 9)):
        provider = ModuleType(f"palette_{suffix}")
        setattr(provider, field, value)
        provider.unused = sys
        monkeypatch.setitem(sys.modules, provider.__name__, provider)

    async def gateway(scope, receive, send):
        values = []
        for suffix, field in (("red", "small"), ("blue", "large")):
            source = __import__(f"palette_{suffix}", fromlist=[field])
            value = getattr(source, field, None)
            values.append(value)
        return values

    artifact = build_native_artifact(gateway, tmp_path / "finite.bin")
    for key in ("palette_red", "palette_blue"):
        monkeypatch.delitem(sys.modules, key)
    assert asyncio.run(load_program(artifact)({}, None, None)) == [3, 9]


@native_target
def test_transitive_keyword_specialization_keeps_evaluation_order(tmp_path):
    from tgpkhot.loader import load_program

    ns = {}
    exec("events = []\n"
         "def expression(part):\n"
         "    events.append(part)\n"
         "    return 'n ' + part\n"
         "def compute(n, *, source): return eval(source)\n"
         "def forward(source, n): return compute(n, source=source)\n"
         "async def gateway(scope, receive, send):\n"
         "    a = forward(expression('+ 1'), scope['value'])\n"
         "    b = forward(expression('* 2'), scope['value'])\n"
         "    return a, b, events\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "chain.bin")
    assert ns["events"] == []
    app = load_program(target)
    assert asyncio.run(app({"value": 8}, None, None)) == (9, 16, ["+ 1", "* 2"])


@native_target
def test_unknown_forwarded_input_does_not_reuse_constant_variant(tmp_path):
    ns = {}
    exec("def compute(*, source): return eval(source)\n"
         "def forward(text): return compute(source=text)\n"
         "async def gateway(scope, receive, send):\n"
         "    return forward('1'), forward(scope)\n", ns)
    target = tmp_path / "unbounded.bin"
    with pytest.raises(ValueError, match="eval"):
        build_native_artifact(ns["gateway"], target)
    assert not target.exists()


@native_target
def test_deferred_module_alias_used_in_nested_code(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("nested_provider")
    provider.number = 18
    provider.unused = sys
    monkeypatch.setitem(sys.modules, provider.__name__, provider)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = tmp_path / "outer_reader.py"
    source.write_text("import nested_provider as alias\n"
                      "class Reader:\n"
                      "    def read(self): return alias.number\n")
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from outer_reader import Reader\n"
         "    return Reader().read()\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "nested.bin")
    source.unlink()
    monkeypatch.delitem(sys.modules, provider.__name__)
    assert asyncio.run(load_program(target)({}, None, None)) == 18


@native_target
def test_late_extension_reads_initialized_compiled_package(tmp_path, monkeypatch):
    import sysconfig
    from tgpkhot.loader import load_program

    package = tmp_path / "late_ext"
    package.mkdir()
    monkeypatch.syspath_prepend(str(tmp_path))
    init = package / "__init__.py"
    init.write_text("value = 42\n")
    source = tmp_path / "part.c"
    source.write_text("""
#include <Python.h>
static struct PyModuleDef def = { PyModuleDef_HEAD_INIT, "part", NULL, -1, NULL };
PyMODINIT_FUNC PyInit_part(void) {
    PyObject *parent = PyImport_ImportModule("late_ext");
    if (!parent) return NULL;
    PyObject *value = PyObject_GetAttrString(parent, "value");
    Py_DECREF(parent);
    if (!value) return NULL;
    PyObject *m = PyModule_Create(&def);
    if (!m || PyModule_AddObjectRef(m, "answer", value) < 0) Py_CLEAR(m);
    Py_DECREF(value);
    return m;
}
""")
    binary = package / "part.so"
    subprocess.run(["cc", "-shared", "-fPIC", "-I" + sysconfig.get_path("include"),
                    str(source), "-o", str(binary)], check=True)
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from late_ext.part import answer\n"
         "    return answer\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "late-elf.bin")
    init.unlink()
    binary.unlink()
    app = load_program(target)
    for _ in range(2):
        assert asyncio.run(app({}, None, None)) == 42
        assert "late_ext" not in sys.modules
        assert "late_ext.part" not in sys.modules


@native_target
def test_caller_discovered_import_is_linked_before_emission(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("caller_provider")
    exec("def convert(n): return n * 7", vars(provider))
    monkeypatch.setitem(sys.modules, provider.__name__, provider)
    ns = {}
    exec("def read(name, n): return __import__(name).convert(n)\n"
         "def forward(prefix, n): return read(prefix + '_provider', n)\n"
         "async def gateway(scope, receive, send): return forward('caller', scope)\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "resolved.bin")
    monkeypatch.delitem(sys.modules, provider.__name__)
    assert asyncio.run(load_program(target)(6, None, None)) == 42


@native_target
def test_literal_import_returns_root_of_deferred_tree(tmp_path, monkeypatch):
    from tgpkhot.loader import load_program

    monkeypatch.syspath_prepend(str(tmp_path))
    package = tmp_path / "provider_tree"
    package.mkdir()
    init = package / "__init__.py"
    init.write_text("base = 13\n")
    child = package / "leaf.py"
    child.write_text("from . import base\nvalue = base * 2\n")
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    return __import__('provider_tree.leaf').leaf.value\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "tree.bin")
    child.unlink()
    init.unlink()
    assert asyncio.run(load_program(target)({}, None, None)) == 26


@native_target
def test_wildcard_namespace_preserves_super_fallback(tmp_path, monkeypatch):
    from tgpkhot.loader import load_program

    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "parent_names.py").write_text("class Parent:\n    def count(self): return 4\n")
    (tmp_path / "child_names.py").write_text(
        "from parent_names import *\n"
        "class Child(Parent):\n"
        "    def count(self): return super().count() + super(Child, self).count() + 1\n"
    )
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from child_names import Child\n"
         "    return Child().count()\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "parent.bin")
    assert asyncio.run(load_program(target)({}, None, None)) == 9


@native_target
def test_module_identity_shared_across_globals_imports_and_cells(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("shared_ns")
    module.unused = sys
    exec("count = 2\ndef advance():\n    global count\n    count += 1", vars(module))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    ns = {"alias": module}
    exec("def factory(cell):\n"
         "    def read(): return cell.count\n"
         "    return read\n"
         "read = factory(alias)\n"
         "async def gateway(scope, receive, send):\n"
         "    from shared_ns import advance\n"
         "    other = alias\n"
         "    advance()\n"
         "    return other.count, read(), hasattr(alias, 'count')\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "shared.bin")
    monkeypatch.delitem(sys.modules, "shared_ns")
    app = load_program(target)
    assert asyncio.run(app({}, None, None)) == (3, 3, True)
    assert asyncio.run(app({}, None, None)) == (4, 4, True)
    assert module.count == 2


@native_target
def test_module_field_relocation_across_deferred_units(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    parent = ModuleType("captured_ns")
    parent.child = ModuleType("captured_ns.child")
    parent.child.answer = 21
    parent.child.unused = sys
    monkeypatch.setitem(sys.modules, parent.__name__, parent)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = tmp_path / "consumer_ns.py"
    source.write_text("from captured_ns import child as nested\n"
                      "def read(): return nested.answer * 2\n")
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from consumer_ns import read\n"
         "    return read()\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "nested.bin")
    source.unlink()
    monkeypatch.delitem(sys.modules, parent.__name__)
    assert asyncio.run(load_program(target)({}, None, None)) == 42


@native_target
def test_module_writes_invalidate_direct_reads_and_preserve_identity(tmp_path):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("mutable_ns")
    provider.count = 3
    provider.unused = object()
    provider.__loader__ = object()  # projection cannot require loader reconstruction
    ns = {"first": provider, "second": provider}
    exec("def read(): return second.count\n"
         "async def gateway(scope, receive, send):\n"
         "    previous = read()\n"
         "    first.count = scope\n"
         "    return first is second, previous, read()\n", ns)
    app = load_program(build_native_artifact(ns["gateway"], tmp_path / "write.bin"))
    assert asyncio.run(app(6, None, None)) == (True, 3, 6)
    assert asyncio.run(app(12, None, None)) == (True, 6, 12)
    assert provider.count == 3


@native_target
def test_complete_namespace_cycles_and_unknown_reads(tmp_path):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("cyclic_ns")
    provider.self = provider
    provider.value = 8
    ns = {"provider": provider}
    exec("async def gateway(scope, receive, send):\n"
         "    return getattr(provider, scope)\n", ns)
    app = load_program(build_native_artifact(ns["gateway"], tmp_path / "cycle.bin"))
    linked = asyncio.run(app("self", None, None))
    assert linked is linked.self and linked is not provider
    assert asyncio.run(app("value", None, None)) == 8
    assert set(vars(linked)) == set(vars(provider))


@native_target
def test_unbounded_module_lookup_with_opaque_loader_blocks_export(tmp_path):
    from types import ModuleType

    provider = ModuleType("opaque_loader")
    provider.__loader__ = object()
    ns = {"provider": provider}
    exec("async def gateway(scope, receive, send):\n"
         "    return getattr(provider, scope)\n", ns)
    artifact = tmp_path / "blocked.bin"
    with pytest.raises(ValueError, match="complete namespace"):
        build_native_artifact(ns["gateway"], artifact)
    assert not artifact.exists()


@native_target
def test_lazy_module_forwarding_links_requested_members_only(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("forward_provider")
    provider.answer = 41
    provider.__loader__ = object()
    facade = ModuleType("lazy_facade")
    facade.provider = provider
    exec("def __getattr__(key): return getattr(provider, key)", vars(facade))
    monkeypatch.setitem(sys.modules, facade.__name__, facade)
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    from lazy_facade import answer\n"
         "    return answer + 1\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "forward.bin")
    monkeypatch.delitem(sys.modules, facade.__name__)
    assert asyncio.run(load_program(target)({}, None, None)) == 42


@native_target
@pytest.mark.parametrize("escape", [False, True])
def test_attribute_hook_domain_requires_private_receiver(tmp_path, escape):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("hook_provider")
    provider.value = 7
    provider.__loader__ = object()
    ns = {"provider": provider, "__name__": "lookup_owner"}
    body = "return box" if escape else "return box.value"
    exec("class Lookup:\n"
         "    def __getattr__(self, key):\n"
         "        item = getattr(provider, key, None)\n"
         "        self.__dict__[key] = item\n"
         "        return item\n"
         "box = Lookup()\n"
         f"async def gateway(scope, receive, send): {body}\n", ns)
    target = tmp_path / "hook.bin"
    if escape:
        with pytest.raises(ValueError, match="complete namespace"):
            build_native_artifact(ns["gateway"], target)
        return
    app = load_program(build_native_artifact(ns["gateway"], target))
    assert asyncio.run(app({}, None, None)) == 7
    assert not vars(ns["box"])


@native_target
def test_module_alias_captured_in_new_cell(tmp_path):
    from types import ModuleType
    from tgpkhot.loader import load_program

    provider = ModuleType("cell_provider")
    provider.__loader__ = object()
    provider.answer = 42
    ns = {"provider": provider}
    exec("async def gateway(scope, receive, send):\n"
         "    alias = provider\n"
         "    def read(): return alias.answer\n"
         "    return read()\n", ns)
    app = load_program(build_native_artifact(ns["gateway"], tmp_path / "cell-alias.bin"))
    assert asyncio.run(app({}, None, None)) == 42


@native_target
def test_lru_restores_recency_aliases_counters_and_typed_keyword_keys(tmp_path):
    from functools import lru_cache
    from tgpkhot.loader import load_program

    calls = []

    @lru_cache(maxsize=2, typed=True)
    def compute(*, n):
        calls.append(n)
        return [len(calls)]

    saved = compute(n=1)
    compute(n=1.0)
    compute(n=1)

    async def gateway(scope, receive, send):
        result = compute(n=scope)
        return result, result is saved, tuple(compute.cache_info()), tuple(calls)

    target = build_native_artifact(gateway, tmp_path / "recency.bin")
    app = load_program(target)
    assert asyncio.run(app(2, None, None)) == ([3], False, (1, 3, 2, 2), (1, 1.0, 2))
    assert asyncio.run(app(1, None, None)) == ([1], True, (2, 3, 2, 2), (1, 1.0, 2))
    assert asyncio.run(app(1.0, None, None)) == ([4], False, (2, 4, 2, 2), (1, 1.0, 2, 1.0))
    assert calls == [1, 1.0] and tuple(compute.cache_info()) == (1, 2, 2, 2)


@native_target
@pytest.mark.parametrize("limit", [None, 0, 1])
def test_cache_restores_misses_including_exceptions(tmp_path, limit):
    from functools import lru_cache
    from tgpkhot.loader import load_program

    @lru_cache(maxsize=limit)
    def compute(n):
        return 7 // n

    with pytest.raises(ZeroDivisionError):
        compute(0)
    compute(1)
    compute(1)

    async def gateway(scope, receive, send):
        before = tuple(compute.cache_info())
        result = compute(scope)
        return before, result, tuple(compute.cache_info())

    target = build_native_artifact(gateway, tmp_path / "policies.bin")
    app = load_program(target)
    assert asyncio.run(app(1, None, None)) == asyncio.run(gateway(1, None, None))


@native_target
def test_random_continuation_keeps_gaussian_spare_and_alias(tmp_path):
    import random
    from tgpkhot.loader import load_program

    rng = random.Random(617)
    rng.gauss(0, 1)
    rng.tag = "captured"
    sample = rng.random

    async def gateway(scope, receive, send):
        return rng.gauss(0, 1), sample(), rng.getrandbits(65), rng.tag

    state = rng.getstate()
    target = build_native_artifact(gateway, tmp_path / "rng.bin")
    app = load_program(target)
    assert rng.getstate() == state
    for _ in range(4):
        assert asyncio.run(app({}, None, None)) == asyncio.run(gateway({}, None, None))


@native_target
def test_cache_and_random_state_survive_fresh_process(tmp_path):
    from functools import lru_cache
    from pathlib import Path
    import random
    import tgpkhot

    calls = []
    rng = random.Random(1234)
    rng.gauss(0, 1)

    @lru_cache(maxsize=2)
    def cached(name, **kwargs):
        calls.append(name)
        return (len(calls), tuple(kwargs))

    cached("first", a=1, b=2)
    cached("second")
    cached("first", a=1, b=2)

    async def gateway(scope, receive, send):
        first = cached("first", a=1, b=2)
        reversed_keys = cached("first", b=2, a=1)
        evicted = cached("second")
        return (first, reversed_keys, evicted, tuple(cached.cache_info()),
                tuple(calls), rng.gauss(0, 1), rng.getrandbits(64))

    target = build_native_artifact(gateway, tmp_path / "isolated.bin")
    assert calls == ["first", "second"]
    expected = asyncio.run(gateway({}, None, None))
    subprocess.run([sys.executable, "-I", "-S", "-c", """
import ast, asyncio, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tgpkhot.loader import load_program
app = load_program(Path(sys.argv[2]))
assert asyncio.run(app({}, None, None)) == ast.literal_eval(sys.argv[3])
assert not any(k.startswith("tigrbl") for k in sys.modules)
""", str(Path(tgpkhot.__file__).parent.parent), str(target), repr(expected)], check=True)


@native_target
def test_restored_cache_nodes_survive_dictionary_clear(tmp_path):
    from functools import lru_cache
    import gc
    from tgpkhot.loader import load_program

    @lru_cache(maxsize=3)
    def cached(n):
        return [n]

    for i in range(3):
        cached(i)

    async def gateway(scope, receive, send):
        return cached

    app = load_program(build_native_artifact(gateway, tmp_path / "owners.bin"))
    restored = asyncio.run(app({}, None, None))

    def node_owners(wrapper):
        mapping = next(obj for obj in gc.get_referents(wrapper)
                       if type(obj) is dict and 0 in obj)
        return tuple(sys.getrefcount(mapping[i]) for i in range(3))

    assert node_owners(restored) == node_owners(cached)
    restored.cache_clear()
    assert restored.cache_info().currsize == 0
    assert restored(4) == [4]


@native_target
def test_bare_cache_links_values_reachable_only_through_entries(tmp_path):
    from functools import lru_cache
    from typing import ParamSpec
    from urllib.parse import urlsplit
    from tgpkhot.loader import load_program

    # Populate through the original callable and remove its reference to
    # the cached objects before capture.
    source = [(urlsplit("https://example.org/a"), ParamSpec("P"))]

    @lru_cache
    def take(key):
        return source.pop()

    take("key")

    async def gateway(scope, receive, send):
        parsed, parameter = take(scope)
        info = tuple(take.cache_info())
        take.cache_clear()
        return parsed.path, parameter.__name__, info, tuple(take.cache_info())

    app = load_program(build_native_artifact(gateway, tmp_path / "bare.bin"))
    assert asyncio.run(app("key", None, None)) == ("/a", "P", (1, 1, 128, 1), (0, 0, 128, 0))


@native_target
def test_import_object_canonical_alias_and_live_globals(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    parent = ModuleType("alias_package")
    parent.__path__ = []
    provider = parent.child = ModuleType("actual_provider")
    for name, module in (("alias_package", parent), ("alias_package.child", provider),
                         ("actual_provider", provider)):
        monkeypatch.setitem(sys.modules, name, module)
    exec("answer = 3\n"
         "def change(key, delta):\n"
         "    mapping = globals()\n"
         "    mapping[key] += delta\n"
         "    return answer\n", vars(provider))
    ns = {}
    exec("async def gateway(scope, receive, send):\n"
         "    import alias_package.child as left\n"
         "    import actual_provider as right\n"
         "    return left is right, left.change(scope, 4), getattr(right, scope)\n", ns)
    target = build_native_artifact(ns["gateway"], tmp_path / "alias_globals.bin")
    for name in ("alias_package", "alias_package.child", "actual_provider"):
        monkeypatch.delitem(sys.modules, name)
    app = load_program(target)
    assert asyncio.run(app("answer", None, None)) == (True, 7, 7)
    assert asyncio.run(app("answer", None, None)) == (True, 11, 11)
    assert provider.answer == 3


@native_target
def test_dynamic_source_module_preserves_metadata(tmp_path, monkeypatch):
    import importlib
    from tgpkhot.loader import load_program

    path = tmp_path / "captured_source.py"
    path.write_text("value = 41\n")
    spec = importlib.util.spec_from_file_location("captured_source", path)
    provider = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, provider)
    spec.loader.exec_module(provider)

    async def gateway(scope, receive, send):
        import captured_source
        return getattr(captured_source, scope)

    target = build_native_artifact(gateway, tmp_path / "source_metadata.bin")
    monkeypatch.delitem(sys.modules, spec.name)
    path.unlink()
    app = load_program(target)
    assert asyncio.run(app("value", None, None)) == 41
    linked = asyncio.run(app("__spec__", None, None))
    assert linked.name == spec.name and linked.origin == spec.origin
    assert linked.loader is asyncio.run(app("__loader__", None, None))
    assert asyncio.run(app("__builtins__", None, None)) is vars(sys.modules["builtins"])


@native_target
def test_explicit_missing_imports_preserve_handler_and_stack(tmp_path, monkeypatch):
    from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
    from tgpkhot.loader import load_program

    async def gateway(scope, receive, send):
        try:
            if scope == 1:
                return str(__import__("missing_native_dependency"))
            if scope == 2:
                return __import__("missing_native_dependency", fromlist=["part"])
            import missing_native_dependency.part
            return missing_native_dependency.part
        except ModuleNotFoundError as exc:
            return exc.name

    with monkeypatch.context() as patch:
        patch.setattr(sys, "meta_path", [BuiltinImporter, FrozenImporter, PathFinder])
        target = build_native_artifact(gateway, tmp_path / "explicit_missing.bin")
    app = load_program(target)
    for mode in (1, 2, 3):
        assert asyncio.run(app(mode, None, None)) == "missing_native_dependency"


@native_target
def test_literal_import_calls_share_deferred_initialization(tmp_path, monkeypatch):
    from tgpkhot.loader import load_program

    monkeypatch.syspath_prepend(str(tmp_path))
    path = tmp_path / "literal_dependency.py"
    path.write_text("token = object()\n")

    async def gateway(scope, receive, send):
        one = __import__("literal_dependency")
        two = __import__("literal_dependency", fromlist=["token"])
        return one.token is two.token

    target = build_native_artifact(gateway, tmp_path / "literal_import.bin")
    path.unlink()
    assert asyncio.run(load_program(target)({}, None, None)) is True


@native_target
def test_frame_mappings_passed_to_native_callee(tmp_path, monkeypatch):
    from types import ModuleType
    from tgpkhot.loader import load_program

    module = ModuleType("frame_owner")
    monkeypatch.setitem(sys.modules, "frame_owner", module)
    exec("value = 2\n"
         "def mutate(ns, frame):\n"
         "    ns['value'] += frame['scope']\n"
         "    ns['locals'] = replacement\n"
         "def replacement(): return {'scope': 5}\n"
         "async def gateway(scope, receive, send):\n"
         "    mutate(globals(), locals())\n"
         "    return value\n", vars(module))
    target = build_native_artifact(module.gateway, tmp_path / "frames.bin")
    monkeypatch.delitem(sys.modules, module.__name__)
    app = load_program(target)
    assert asyncio.run(app(7, None, None)) == 9
    assert asyncio.run(app(7, None, None)) == 14
    assert module.value == 2


@native_target
def test_function_identity_does_not_demand_executable_body(tmp_path):
    import json
    from tgpkhot.loader import load_program

    ns = {"__name__": "identity_fixture"}
    exec("def left(source): return eval(source)\n"
         "def right(source): return exec(source)\n"
         "alias = left\n"
         "async def gateway(scope, receive, send):\n"
         "    return left is alias, left is not right, right is alias\n", ns)
    report = tmp_path / "identity.json"
    app = load_program(build_native_artifact(ns["gateway"], tmp_path / "identity.bin", discovery_report=report))
    assert asyncio.run(app(None, None, None)) == (True, True, False)
    preflight = json.loads(report.read_text())["native_preflight"]
    assert preflight["functions_checked"] == 1
    assert preflight["analysis"]["identity_comparisons"] == 3


@native_target
@pytest.mark.parametrize("use, reason", [("helper(scope)", "call"), ("callbacks", "retained reference")])
def test_body_demand_distinguishes_calls_and_escaped_callbacks(tmp_path, use, reason):
    import json

    ns = {"__name__": "demand_fixture"}
    exec("def helper(source): return eval(source)\n"
         "callbacks = [helper]\n"
         f"async def gateway(scope, receive, send): return {use}\n", ns)
    report = tmp_path / "blocked.json"
    with pytest.raises(ValueError, match="unlinked global 'eval'"):
        build_native_artifact(ns["gateway"], tmp_path / "blocked.bin", discovery_report=report)
    demand = json.loads(report.read_text())["native_preflight"]["blockers"][0]["demand"][0]
    assert demand["conservative"] == (reason != "call")
    assert [step["reason"] for step in demand["steps"]] == ["entry", reason]
    assert not (tmp_path / "blocked.bin").exists()


@native_target
def test_bound_property_is_an_execution_edge_without_running_getter(tmp_path):
    import json

    class Gateway:
        @property
        def operation(self):
            self.touched = True
            return eval(self.source)

        async def __call__(self, scope, receive, send):
            return self.operation

    gateway = Gateway()
    report = tmp_path / "getter.json"
    with pytest.raises(ValueError, match="unlinked global 'eval'"):
        build_native_artifact(gateway.__call__, tmp_path / "getter.bin", discovery_report=report)
    assert not hasattr(gateway, "touched")
    demand = json.loads(report.read_text())["native_preflight"]["blockers"][0]["demand"][0]
    assert [step["reason"] for step in demand["steps"]] == ["entry", "property"]
    assert not demand["conservative"]


@native_target
@pytest.mark.parametrize("escape", [False, True])
def test_closed_target_set_elides_only_dead_registry_bodies(tmp_path, escape):
    import json
    from tgpkhot.loader import load_program

    def double(value):
        return value * 2

    def triple(value):
        return value * 3

    def dynamic(source):
        return eval(source)

    handlers = {"first": double, "second": triple, "unknown": dynamic}

    async def closed(scope, receive, send):
        selected = "first" if scope else "second"
        return handlers[selected](7)

    async def exposed(scope, receive, send):
        send(handlers)
        return handlers["first"](7)

    report = tmp_path / "proof.json"
    target = tmp_path / "compiled.bin"
    if escape:
        with pytest.raises(ValueError, match="unlinked global 'eval'"):
            build_native_artifact(exposed, target, discovery_report=report)
        assert not target.exists()
    else:
        program = load_program(build_native_artifact(closed, target, discovery_report=report))
        assert [asyncio.run(program(x, None, None)) for x in [True, False]] == [14, 21]
        proof = json.loads(report.read_text())["native_preflight"]
        assert proof["functions_checked"] == 3
        assert proof["analysis"]["omitted_entries"] == 1
        assert proof["analysis"]["closed_sites"] == 1
        entry, = proof["target_sets"]["multiple_targets"]
        assert {target.split(".")[-1] for target in entry["targets"]} == {"double", "triple"}
    assert len(handlers) == 3
