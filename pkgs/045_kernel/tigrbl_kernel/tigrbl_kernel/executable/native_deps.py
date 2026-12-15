"""Resolve extension exports for the Linux/amd64 native artifact."""

import abc
import collections.abc as protocols
from hashlib import sha256
from importlib.machinery import ExtensionFileLoader
from itertools import count
import json
from pathlib import Path
import re
import subprocess
import sys
from types import MethodDescriptorType, ModuleType, WrapperDescriptorType
import types
from zipfile import ZIP_DEFLATED, ZipFile


# CPython exposes this type lazily, outside vars(types).
CAPSULE_TYPE = getattr(types, "CapsuleType", None)


class NativeDependencyError(ValueError):
    pass


def extension_module(value):
    if type(value) is not ModuleType:
        return None
    spec = vars(value).get("__spec__")
    if spec is None or type(getattr(spec, "loader", None)) is not ExtensionFileLoader:
        return None
    name = vars(value).get("__name__")
    if (type(name) is str and name == spec.name and sys.modules.get(name) is value
            and name.partition(".")[0] not in sys.stdlib_module_names):
        return name
    return None


def is_extension_type(cls):
    module = sys.modules.get(type.__getattribute__(cls, "__module__"))
    spec = vars(module).get("__spec__") if module is not None else None
    return isinstance(getattr(spec, "loader", None), ExtensionFileLoader)


def host_native_type(cls):
    """Only named, identity-checked native types from the target standard library."""
    module = type.__getattribute__(cls, "__module__")
    if type(module) is not str or module not in sys.stdlib_module_names or module == "builtins":
        return None
    owner = sys.modules.get(module)
    name = type.__getattribute__(cls, "__name__")
    if owner is None or vars(owner).get(name) is not cls or not name.isidentifier():
        return None
    if any(type(member) in (MethodDescriptorType, WrapperDescriptorType)
           and member.__objclass__ is cls for member in vars(cls).values()):
        return module, name
    return None


def native_constructor_args(value, owners=None):
    cls = type(value)
    reducer = vars(cls).get("__reduce__")
    # Inherited native protocols are usable only if the complete recipe
    # reconstructs the concrete subclass and needs no additional state.
    if reducer is None and is_extension_type(cls) and cls.__reduce_ex__ is object.__reduce_ex__:
        reducer = next((vars(base)["__reduce__"] for base in cls.__mro__[1:]
                        if base is not object and "__reduce__" in vars(base)), None)
    if (type(reducer) is not MethodDescriptorType
            and type(vars(cls).get("__getinitargs__")) is not MethodDescriptorType):
        return None
    if "__next__" in vars(cls) and cls is not count:
        return None
    native = is_extension_type(cls) or (owners is not None and owners.native_owner(cls) is not None)
    if not host_native_type(cls) and (not native or cls.__module__.partition(".")[0] in sys.stdlib_module_names):
        return None
    try:
        if type(reducer) is MethodDescriptorType and reducer.__objclass__ in cls.__mro__:
            recipe = reducer(value)
        elif (type(vars(cls).get("__getinitargs__")) is MethodDescriptorType
              and cls.__getstate__ is object.__getstate__ and not hasattr(cls, "__setstate__")):
            recipe = object.__reduce_ex__(value, 5)
        else:
            return None
    except Exception:
        # A native object may expose reduction only for particular states.
        return None
    if (type(recipe) is tuple and 2 <= len(recipe) <= 6
            and recipe[0] is cls and type(recipe[1]) is tuple
            and all(part is None for part in recipe[2:])):
        return recipe[1]
    return None


# These libraries belong to the Linux target ABI. Other ELF dependencies
# need their own relocations before the extension can travel with the app.
_SYSTEM_LIBRARIES = frozenset({
    "ld-linux-x86-64.so.2", "libc.so.6", "libdl.so.2", "libgcc_s.so.1", "libm.so.6",
    "libstdc++.so.6", "libpthread.so.0", "librt.so.1", "libutil.so.1",
})


class NativeDependencies:
    def __init__(self):
        self.modules = {}
        self.payloads = {}
        self.libraries = {}
        self.deferred = set()
        self._type_exports = None
        self._capsules = {}
        self._type_witnesses = {}
        self._registrations = {}

    def registered_type(self, cls):
        """Prove that loading one ELF publishes a private type via a host ABC."""
        if type(cls) is not type or not any(
            type(item) in (MethodDescriptorType, WrapperDescriptorType) and item.__objclass__ is cls
            for item in vars(cls).values()
        ):
            return None
        package = cls.__module__.partition(".")[0]
        if package in sys.stdlib_module_names:
            return None
        for key, protocol in vars(protocols).items():
            if type(protocol) is not abc.ABCMeta or not key.isidentifier():
                continue
            if not any(ref() is cls for ref in abc._get_dump(protocol)[0]):
                continue
            for name, mod in tuple(sys.modules.items()):
                if name.partition(".")[0] != package or type(mod) is not ModuleType:
                    continue
                spec = vars(mod).get("__spec__")
                if not isinstance(getattr(spec, "loader", None), ExtensionFileLoader) or spec.name != name:
                    continue
                if name not in self._registrations:
                    self._registrations[name] = _extension_registrations(name, spec.origin)
                if (key, cls.__module__, cls.__qualname__) in self._registrations[name]:
                    if name not in self.modules:
                        self.modules[name], self.libraries[name] = self._embed(Path(spec.origin))
                    return key, cls.__module__, cls.__qualname__
        return None

    def native_owner(self, value):
        # Some extensions expose a type through a Python package re-export.
        # Resolve its actual binary owner by identity, never by similar names.
        if self._type_exports is None:
            self._type_exports = {}
            for name, module in tuple(sys.modules.items()):
                if type(module) is not ModuleType or name.partition(".")[0] in sys.stdlib_module_names:
                    continue
                spec = vars(module).get("__spec__")
                if not isinstance(getattr(spec, "loader", None), ExtensionFileLoader) or spec.name != name:
                    continue
                for attr, item in tuple(vars(module).items()):
                    if type(attr) is not str or not attr.isidentifier():
                        continue
                    # A binary may expose instances of a private native type.
                    # Record a symbol whose runtime type can supply that owner.
                    self._type_witnesses.setdefault(id(type(item)), (name, item))
                    if type(item) is CAPSULE_TYPE:
                        self._capsules.setdefault(id(item), name)
                    if type(item) is type and (
                        item.__module__.partition(".")[0] == name.partition(".")[0]
                    ):
                        self._type_exports.setdefault(id(item), name)
        return self._type_exports.get(id(value))

    def capsule_symbol(self, value):
        self.native_owner(type(value))
        owner = self._capsules.get(id(value))
        return self.resolve(value, owner) if owner else None

    def link_module(self, name):
        if not all(part.isidentifier() for part in name.split(".")):
            raise NativeDependencyError(f"invalid extension module name {name!r}")
        if name not in self.modules:
            spec = vars(sys.modules[name])["__spec__"]
            self.modules[name], self.libraries[name] = self._embed(Path(spec.origin))
        self.deferred.discard(name)

    def type_witness(self, cls):
        if not any(type(member) in (MethodDescriptorType, WrapperDescriptorType)
                   and member.__objclass__ is cls for member in vars(cls).values()):
            return None
        if self.native_owner(cls) is not None:
            return None
        witness = self._type_witnesses.get(id(cls))
        if witness is not None:
            module, item = witness
            if type(item) is cls:
                return self.resolve(item, module)
        return None

    def resolve(self, value, module_name):
        if (type(value) is type and not is_extension_type(value)
                and any(type(member) in (MethodDescriptorType, WrapperDescriptorType)
                        and member.__objclass__ is value for member in vars(value).values())):
            module_name = self.native_owner(value) or module_name
        module = sys.modules.get(module_name)
        spec = vars(module).get("__spec__") if module is not None else None
        if not isinstance(getattr(spec, "loader", None), ExtensionFileLoader):
            return None
        if not all(part.isidentifier() for part in module_name.split(".")):
            raise NativeDependencyError(f"invalid extension module name {module_name!r}")
        name = next((name for name, export in vars(module).items() if export is value and name.isidentifier()), None)
        if name is None:
            return None
        self.link_module(module_name)
        return module_name, name

    def defer(self, name, origin):
        if name not in self.modules:
            member, libraries = self._embed(Path(origin))
            self.modules[name] = member
            self.libraries[name] = libraries
            self.deferred.add(name)

    def _embed(self, path):
        try:
            dynamic = subprocess.run(
                ["readelf", "-dW", str(path)], check=True, capture_output=True, text=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise NativeDependencyError(f"cannot inspect ELF dependencies of {path.name}: {exc}") from exc
        needed = set(re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dynamic))
        if missing := needed - _SYSTEM_LIBRARIES:
            raise NativeDependencyError(f"{path.name} has unlinked ELF dependencies: {', '.join(sorted(missing))}")
        if "(RPATH)" in dynamic or "(RUNPATH)" in dynamic:
            raise NativeDependencyError(f"{path.name} has an unlinked ELF library search path")
        raw = path.read_bytes()
        member = f"native/{sha256(raw).hexdigest()}.so"
        self.payloads.setdefault(member, raw)
        return member, sorted(needed)

    def report(self):
        return {
            name: {"member": member, "system_libraries": self.libraries[name]}
            for name, member in sorted(self.modules.items())
        }

    def append_to(self, artifact):
        if not self.modules:
            return
        with ZipFile(artifact, "a", compression=ZIP_DEFLATED, compresslevel=9) as archive:
            archive.writestr("native-deps.json", json.dumps(self.modules, sort_keys=True, separators=(",", ":")))
            if self.deferred:
                archive.writestr("native-deferred.json", json.dumps(sorted(self.deferred)))
            for member, raw in sorted(self.payloads.items()):
                archive.writestr(member, raw)


def _extension_registrations(name, path):
    # Use a fresh interpreter: the application may have added registrations
    # that the binary alone would never reproduce.
    probe = """
import abc, collections.abc as protocols, importlib.util, json, sys
def members():
    return {(k, t) for k, p in vars(protocols).items() if type(p) is abc.ABCMeta
            for ref in abc._get_dump(p)[0] if (t := ref()) is not None}
before = members()
spec = importlib.util.spec_from_file_location(sys.argv[1], sys.argv[2])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(json.dumps([(k, t.__module__, t.__qualname__) for k, t in members() - before]))
"""
    try:
        result = subprocess.run([sys.executable, "-I", "-S", "-c", probe, name, path],
                                capture_output=True, text=True, timeout=15, check=True)
        return {tuple(row) for row in json.loads(result.stdout)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return set()
