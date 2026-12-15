"""Load a native program and its bundled extension modules."""

from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
from importlib.machinery import ExtensionFileLoader, ModuleSpec
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import platform
import sys
from threading import RLock, get_ident
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


class _BundledImports:
    def __init__(self, paths, parents):
        self.paths = paths
        self.parents = parents
        self.thread = get_ident()

    def find_spec(self, fullname, path=None, target=None):
        if get_ident() != self.thread:
            return None
        if fullname in self.paths:
            source = self.paths[fullname]
            return spec_from_file_location(fullname, source, loader=ExtensionFileLoader(fullname, source))
        if fullname in self.parents:
            spec = ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = []
            return spec
        if fullname.partition(".")[0] not in sys.stdlib_module_names:
            raise ImportError(f"TGPKHOT extension initialization requires unlinked module {fullname!r}")
        return None


_extension_lock = RLock()


class _DeferredImports:
    """Initialize bundled ELF files at first use, with compiled package siblings."""

    def __init__(self, paths, modules):
        self.paths = paths
        self.modules = modules

    def __call__(self, name, initialized):
        with _extension_lock:
            if name in self.modules:
                return self.modules[name]
            if name not in self.paths:
                raise ImportError(f"Unknown bundled extension {name!r}")
            root = name.partition(".")[0]
            siblings = {k: v for k, v in initialized.items() if k.partition(".")[0] == root}
            siblings.update(self.modules)
            if name in sys.modules or any(k in sys.modules and sys.modules[k] is not v
                                          for k, v in siblings.items()):
                raise ImportError(f"Conflicting extension namespace for {name!r}")
            added = {k: v for k, v in siblings.items() if k not in sys.modules}
            finder = _BundledImports({name: self.paths[name]}, set())
            sys.meta_path.insert(0, finder)
            try:
                sys.modules.update(added)
                spec = finder.find_spec(name)
                module = module_from_spec(spec)
                sys.modules[name] = module
                spec.loader.exec_module(module)
                self.modules[name] = module
                return module
            finally:
                sys.meta_path.remove(finder)
                sys.modules.pop(name, None)
                for key, value in added.items():
                    if sys.modules.get(key) is value:
                        del sys.modules[key]


@contextmanager
def _bundled_imports(artifact):
    try:
        archive = ZipFile(artifact)
    except BadZipFile:
        yield
        return
    staging = TemporaryDirectory(prefix="tgpkhot-native-")
    try:
        with archive:
            paths, parents = _extract_dependencies(archive, Path(staging.name))
            deferred = set(json.loads(archive.read("native-deferred.json"))) if "native-deferred.json" in archive.namelist() else set()
            if not deferred <= paths.keys():
                raise ValueError("Unknown deferred extension")
        names = paths.keys() | parents
        if conflicts := (names & sys.modules.keys()) | (paths.keys() & parents):
            raise ImportError(f"Conflicting TGPKHOT extension namespaces: {', '.join(sorted(conflicts))}")
        finder = _BundledImports(paths, parents)
        sys.meta_path.insert(0, finder)
        try:
            modules = {name: import_module(name) for name in paths if name not in deferred}
            sys._tgpkhot_native_modules = modules
            yield staging, modules, _DeferredImports({k: paths[k] for k in deferred}, modules)
        finally:
            vars(sys).pop("_tgpkhot_native_modules", None)
            sys.meta_path.remove(finder)
            # Keep the linked module objects private to the program. The
            # gateway can then import its own packages under their real names.
            for name in names:
                sys.modules.pop(name, None)
    except BaseException:
        staging.cleanup()
        raise


def _extract_dependencies(archive, directory):
    try:
        paths = {}
        parents = set()
        manifest = json.loads(archive.read("native-deps.json"))
        if not isinstance(manifest, dict):
            raise ValueError("Invalid TGPKHOT dependency manifest")
        for name, member in manifest.items():
            parts = name.split(".")
            if not all(part.isidentifier() for part in parts) or parts[0] in sys.stdlib_module_names:
                raise ValueError(f"Invalid bundled extension module name {name!r}")
            raw = archive.read(member)
            expected = f"native/{sha256(raw).hexdigest()}.so"
            if member != expected:
                raise ValueError(f"Invalid bundled extension payload for {name!r}")
            target = directory / Path(member).name
            if not target.exists():
                target.write_bytes(raw)
            paths[name] = str(target)
            parents.update(".".join(parts[:index]) for index in range(1, len(parts)))
    except (BadZipFile, KeyError, TypeError, UnicodeError) as exc:
        raise ValueError("Invalid TGPKHOT dependency archive") from exc
    return paths, parents


def load_program(path: Path):
    if (
        platform.system() != "Linux"
        or platform.machine() != "x86_64"
        or sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 13)
    ):
        raise ValueError("This runner requires Linux amd64 CPython 3.13")
    resolved = str(path.resolve(strict=True))
    name = "_tgpkhot_program"
    loader = ExtensionFileLoader(name, resolved)
    spec = spec_from_file_location(name, resolved, loader=loader)
    with _bundled_imports(resolved) as bundle:
        module = module_from_spec(spec)
        loader.exec_module(module)
        if getattr(module, "ABI_VERSION", None) != 1:
            raise ValueError("Unsupported native TGPKHOT program ABI")
        if bundle is not None:
            module._dependency_storage = bundle
            module._load_extension = bundle[2]
        return module.create_app()
