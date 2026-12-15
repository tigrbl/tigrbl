"""Same-environment replay proof for trusted, locally built CPython plans."""

import io
from inspect import signature
import pickle
from pathlib import Path, PurePath
import sys
import sysconfig

from ..core import Kernel
from ..models import KernelPlan
from ..utils import _opspecs, _table_iter


def replay_abi() -> tuple[str, str | None]:
    return sys.version.split()[0], sysconfig.get_config_var("SOABI")


def _registrations(app, kernel: Kernel) -> dict[tuple[str, ...], object]:
    bindings = {
        ("app",): app,
        ("runtime",): app.runtime,
        ("kernel",): kernel,
    }
    for model in _table_iter(app):
        key = ("table", model.__module__, model.__qualname__)
        if bindings.setdefault(key, model) is not model:
            raise ValueError(f"Ambiguous bootstrap table registration: {key!r}")
    return bindings


def _startup_callables(app) -> dict[tuple[str, ...], object]:
    """Bind registered callbacks to the live objects that bootstrap supplied."""
    bindings = {}
    sink = getattr(app, "trace_sink", None)
    if callable(sink):
        bindings[("trace_sink",)] = sink
    for index, route in enumerate(getattr(app, "routes", ())):
        endpoint = getattr(route, "handler", None)
        if callable(endpoint):
            key = ("route", str(index), route.path_template, str(route.name), *sorted(route.methods or ()))
            bindings[key] = endpoint
            try:
                parameters = signature(endpoint).parameters.values()
            except (TypeError, ValueError):
                continue
            for parameter in parameters:
                dependency = getattr(parameter.default, "dependency", None)
                if callable(dependency):
                    bindings[(*key, "dependency", parameter.name)] = dependency
    for route in getattr(app, "websocket_routes", ()):
        key = ("websocket", route.protocol, route.path_template, route.name)
        handler = route.handler
        if bindings.setdefault(key, handler) is not handler:
            raise ValueError(f"Ambiguous bootstrap WebSocket registration: {key!r}")
    return bindings


def save_plan(
    app, *, pickler_type: type[pickle.Pickler], resource_paths=None, startup_objects=None,
) -> bytes:
    """Capture the runtime's full packed plan, using bootstrap relocations."""
    kernel = app.runtime.kernel
    plan = kernel.kernel_plan(app)
    labels = kernel.kernelz_payload(app)
    bindings = _registrations(app, kernel)
    startup = {} if startup_objects is None else startup_objects
    registrations = {("bootstrap", name): value for name, value in startup.items()}
    registrations.update(_startup_callables(app))
    registrations.update(bindings)
    symbols = {id(value): key for key, value in registrations.items()}
    paths = {} if resource_paths is None else resource_paths

    class PlanPickler(pickler_type):
        def persistent_id(self, value):
            symbol = symbols.get(id(value))
            if symbol is not None:
                return symbol
            if isinstance(value, PurePath) or type(value) is str:
                member = paths.get(str(value))
                if member is not None:
                    return ("resource", member, "string" if type(value) is str else "path")
            return None

    output = io.BytesIO()
    direct_chains = {
        (model, operation.alias): kernel._build_op(model, operation.alias)
        for model in _table_iter(app)
        for operation in _opspecs(model)
    }
    PlanPickler(output, protocol=5).dump((plan, labels, frozenset(bindings), direct_chains))
    return output.getvalue()


def restore_trusted_plan(
    app, saved: bytes, *, resource_paths=None, startup_objects=None,
) -> tuple[KernelPlan, tuple[tuple[str, ...], ...]]:
    """Resolve saved identities from the replayed bootstrap and install the plan."""
    kernel = app.runtime.kernel
    bindings = _registrations(app, kernel)
    startup = {} if startup_objects is None else startup_objects
    relocations = {("bootstrap", name): value for name, value in startup.items()}
    relocations.update(_startup_callables(app))
    relocations.update(bindings)
    paths = {} if resource_paths is None else resource_paths
    resolved = set()

    class PlanUnpickler(pickle.Unpickler):
        def persistent_load(self, key):
            if isinstance(key, tuple) and len(key) == 3 and key[0] == "resource":
                _, member, representation = key
                if member in paths and representation in ("string", "path"):
                    return str(paths[member]) if representation == "string" else Path(paths[member])
                raise pickle.UnpicklingError(f"Unresolved packaged resource: {key!r}")
            try:
                value = relocations[key]
            except (KeyError, TypeError):
                raise pickle.UnpicklingError(f"Unresolved bootstrap registration: {key!r}") from None
            resolved.add(key)
            return value

    plan, labels, saved_registrations, *direct = PlanUnpickler(io.BytesIO(saved)).load()
    if not isinstance(plan, KernelPlan):
        raise ValueError("Saved artifact does not contain a kernel plan")
    if saved_registrations != bindings.keys():
        raise ValueError("Bootstrap registrations differ from the saved plan")
    for operation in plan.opmeta:
        model = operation.model
        key = ("table", model.__module__, model.__qualname__)
        if key in bindings and (bindings[key] is not model or key not in resolved):
            raise ValueError(f"Saved operation did not bind to its registered table: {key!r}")
    if direct and direct[0]:
        kernel.install_replayed_plan(app, plan, labels, direct_chains=direct[0])
    else:
        kernel.install_replayed_plan(app, plan, labels)
    return plan, tuple(sorted(resolved))
