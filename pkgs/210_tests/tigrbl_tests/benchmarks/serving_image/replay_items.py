"""Package and replay a trusted bootstrap with the kernel compiler disabled."""

import argparse
import asyncio
from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path, PurePosixPath
import pickle
import sys
from tempfile import TemporaryDirectory
from types import FunctionType, ModuleType
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from tigrbl_kernel.core import Kernel
from tigrbl_kernel.executable.replay import replay_abi, restore_trusted_plan, save_plan


def schema_fingerprint(args, kwargs):
    import cloudpickle

    return sha256(cloudpickle.dumps((args, kwargs), protocol=5)).hexdigest()


def _resource_files(root, resources):
    files = {}
    for resource in resources:
        path = root / resource
        path.relative_to(root)
        candidates = path.rglob("*") if path.is_dir() else (path,)
        for candidate in candidates:
            candidate.resolve(strict=True).relative_to(root)
            if not candidate.is_dir():
                files[candidate.relative_to(root).as_posix()] = candidate.read_bytes()
    return files


def _resource_paths(root, members):
    paths = {".": root}
    for member in members:
        name = PurePosixPath(member)
        if (
            name.is_absolute() or name.as_posix() != member or member == "."
            or ".." in name.parts or any(c in member for c in ("\\", ":", "\0"))
        ):
            raise ValueError(f"Invalid packaged resource path: {member!r}")
        paths[member] = root.joinpath(*name.parts)
        for directory in name.parents:
            paths[directory.as_posix()] = root.joinpath(*directory.parts)
    return paths


def _load_app(bootstrap, app_attribute, database):
    if app_attribute is not None:
        return getattr(bootstrap, app_attribute)
    app = bootstrap.build_app(database)
    asyncio.run(bootstrap.initialize_app(app))
    return app


def _startup_objects(bootstrap):
    value_types = (type(None), bool, int, float, complex, str, bytes, tuple, frozenset, Path)
    return {
        name: value for name, value in sorted(vars(bootstrap).items())
        if not name.startswith("__") and not isinstance(value, (*value_types, FunctionType, ModuleType, type))
    }


def export(
    source: Path, artifact: Path, *, resources=(), app_attribute=None,
) -> None:
    import cloudpickle
    from tigrbl_concrete._mapping import model as binding

    source = source.resolve()
    root = source.parent
    files = _resource_files(root, resources)
    files.pop(source.name, None)
    source_data = source.read_bytes()
    paths = _resource_paths(root, (source.name, *files))
    views = []
    compile_schema = binding.compile_opview_from_specs

    def record(*args, **kwargs):
        key = schema_fingerprint(args, kwargs)
        view = compile_schema(*args, **kwargs)
        views.append((key, view))
        return view

    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        app = None
        sys.path.insert(0, str(root))
        try:
            with patch.object(binding, "compile_opview_from_specs", record):
                bootstrap = import_module(source.stem)
                if Path(bootstrap.__file__).resolve() != source:
                    raise RuntimeError("Bootstrap resolved outside the requested source")
                app = _load_app(bootstrap, app_attribute, Path(directory) / "export.sqlite3")
            plan = save_plan(
                app, pickler_type=cloudpickle.CloudPickler,
                resource_paths={str(path): member for member, path in paths.items()},
                startup_objects=_startup_objects(bootstrap),
            )
        finally:
            sys.path.remove(str(root))
            if app is not None and app_attribute is None:
                asyncio.run(bootstrap.dispose_app(app))
    schema_data = cloudpickle.dumps(views, protocol=5)
    manifest = {
        "abi": (*replay_abi(), cloudpickle.__version__), "module": source.stem,
        "source_sha256": sha256(source_data).hexdigest(),
        "plan_sha256": sha256(plan).hexdigest(),
        "schemas_sha256": sha256(schema_data).hexdigest(),
        "app_attribute": app_attribute,
        "resources": {member: sha256(data).hexdigest() for member, data in files.items()},
    }
    with ZipFile(artifact, "w", ZIP_DEFLATED) as package:
        package.writestr(source.name, source_data)
        package.writestr("kernel.plan", plan)
        package.writestr("bootstrap.schemas", schema_data)
        for member, data in sorted(files.items()):
            package.writestr(f"resources/{member}", data)
        package.writestr("manifest.json", json.dumps(manifest, sort_keys=True))


def disable_compiler(record_attempt) -> tuple[str, ...]:
    import tigrbl_kernel._compile as compilation
    import tigrbl_kernel.core as core
    import tigrbl_kernel.opview_compiler as opviews

    class CompilerReached(BaseException):
        pass

    def guard(label):
        def disabled(*args, **kwargs):
            record_attempt(label)
            raise CompilerReached(f"Compiler entry point called during saved-plan replay: {label}")

        return disabled

    entry_points = (
        (Kernel, ("compile_plan", "_pack_kernel_plan", "_build_op", "_build_ingress", "_build_egress",
                  "_compile_opview_from_specs", "compile_bootstrap_plan", "_compile_bootstrap_plan")),
        (compilation, ("_compile_plan", "_compile_semantic_plan", "compile_opview_from_specs")),
        (core, ("_compile_semantic_plan", "compile_opview_from_specs")),
        (opviews, ("compile_opview_from_specs",)),
    )
    disabled_names = []
    for owner, names in entry_points:
        for name in names:
            if not hasattr(owner, name):
                raise RuntimeError(f"Compiler guard target missing: {owner.__name__}.{name}")
            label = f"{owner.__name__}.{name}"
            setattr(owner, name, guard(label))
            disabled_names.append(label)
    return tuple(disabled_names)


@contextmanager
def load_replay(artifact: Path):
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        root = Path(directory).resolve()
        try:
            yield _load_replay(artifact, root)
        finally:
            if str(root) in sys.path:
                sys.path.remove(str(root))


def _load_replay(artifact: Path, root: Path):
    import cloudpickle
    from tigrbl_concrete._mapping import model as binding

    with ZipFile(artifact) as package:
        manifest = json.loads(package.read("manifest.json"))
        name = manifest["module"]
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError("Invalid bootstrap module name")
        source = package.read(f"{name}.py")
        saved = package.read("kernel.plan")
        schemas = package.read("bootstrap.schemas")
        files = manifest.get("resources", {})
        paths = _resource_paths(root, (f"{name}.py", *files))
        for member, expected in files.items():
            data = package.read(f"resources/{member}")
            if sha256(data).hexdigest() != expected:
                raise RuntimeError(f"Packaged resource checksum mismatch: {member}")
            path = paths[member]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if tuple(manifest["abi"]) != (*replay_abi(), cloudpickle.__version__):
        raise RuntimeError("Saved plan ABI does not match the replay environment")
    if any(
        sha256(data).hexdigest() != manifest[f"{key}_sha256"]
        for key, data in (("source", source), ("plan", saved), ("schemas", schemas))
    ):
        raise RuntimeError("Saved plan or bootstrap checksum mismatch")
    if name in sys.modules:
        raise RuntimeError(f"Bootstrap {name!r} is already imported")

    audit_path = os.environ.get("TIGRBL_REPLAY_PROOF")
    proof = {"compiler_calls": []}

    def write_proof():
        if audit_path:
            Path(audit_path).write_text(json.dumps(proof), encoding="utf-8")

    def record_attempt(label):
        proof["compiler_calls"].append(label)
        write_proof()

    guards = disable_compiler(record_attempt)
    write_proof()
    expected = paths[f"{name}.py"]
    expected.write_bytes(source)
    sys.path.insert(0, str(root))
    spec = spec_from_file_location(name, expected)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load packaged bootstrap {name!r}")
    views = pickle.loads(schemas)
    expected_views = iter(enumerate(views))
    replayed = 0

    def replay(*args, **kwargs):
        nonlocal replayed
        current = next(expected_views, None)
        if current is None:
            raise RuntimeError("Bootstrap requested an unsaved schema view")
        index, (key, view) = current
        if key != schema_fingerprint(args, kwargs):
            raise RuntimeError(f"Bootstrap schema inputs differ from the saved view at position {index}")
        replayed += 1
        return view

    with patch.object(binding, "compile_opview_from_specs", replay):
        bootstrap = module_from_spec(spec)
        sys.modules[name] = bootstrap
        spec.loader.exec_module(bootstrap)
        if Path(bootstrap.__file__).resolve() != expected:
            raise RuntimeError("The bootstrap did not load from the replay artifact")
        database = Path(os.environ.get("ITEMS_DATABASE", root / "replay.sqlite3"))
        app = _load_app(bootstrap, manifest.get("app_attribute"), database)
    if next(expected_views, None) is not None:
        raise RuntimeError("Bootstrap left saved schema views unused")
    setattr(binding, "compile_opview_from_specs",
            import_module("tigrbl_kernel.opview_compiler").compile_opview_from_specs)
    plan, bindings = restore_trusted_plan(
        app, saved, resource_paths=paths, startup_objects=_startup_objects(bootstrap),
    )
    if app.runtime.kernel.kernel_plan(app) is not plan:
        raise RuntimeError("The serving kernel did not install the saved plan")
    proof.update({
        "bootstrap_from_artifact": True,
        "bootstrap_sha256": manifest["source_sha256"],
        "compiler_entry_points_disabled": len(guards),
        "bootstrap_schema_views_replayed": replayed,
        "operations": len(plan.opmeta),
        "dispatch_selectors": len(plan.opkey_to_meta),
        "templated_rest_bindings": len(plan.proto_indices.get("http.rest", {}).get("templated", ())),
        "bound_registrations": bindings,
        "packaged_resources": sorted(files),
    })
    write_proof()
    print(json.dumps(proof), file=sys.stderr, flush=True)
    return app, proof


def serve(artifact: Path) -> None:
    import uvicorn

    with load_replay(artifact) as (app, _):
        uvicorn.run(app, host="0.0.0.0", port=8000, workers=1, http="h11",
                    access_log=False, log_level="warning", lifespan="on")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("export")
    build.add_argument("source", type=Path)
    build.add_argument("artifact", type=Path)
    build.add_argument("--resource", action="append", type=Path, default=[])
    build.add_argument("--app-attribute")
    run = commands.add_parser("serve")
    run.add_argument("artifact", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        export(args.source, args.artifact, resources=args.resource, app_attribute=args.app_attribute)
    else:
        serve(args.artifact)
