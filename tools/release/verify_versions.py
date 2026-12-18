"""Check distribution identity before upload and verify the bytes served by PyPI."""

import argparse
import ast
import hashlib
import json
import tarfile
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from email.parser import BytesParser
from pathlib import Path

from tools.release.release_automation import normalize_python_project as normalize


def version_modules(directory, name):
    """Find public versions in both flat and src layouts without importing dependencies."""
    for path in sorted(
        [*directory.glob("*/__init__.py"), *directory.glob("src/*/__init__.py")]
    ):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        writes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Name)
            and node.id == "__version__"
            and isinstance(node.ctx, ast.Store)
        ]
        if not writes:
            continue
        expected = ast.parse(f'__version__ = _distribution_version("{name}")').body[0]
        imports = [
            alias
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module == "importlib.metadata"
            for alias in node.names
            if alias.name == "version" and alias.asname == "_distribution_version"
        ]
        fallback = ast.parse(
            '__version__ = _tomllib.load(_manifest)["project"]["version"]'
        ).body[0]
        assignments = [
            ast.dump(node) for node in ast.walk(tree) if isinstance(node, ast.Assign)
        ]
        if (
            len(writes) != 1 + int(ast.dump(fallback) in assignments)
            or not imports
            or ast.dump(expected) not in assignments
        ):
            raise ValueError(f"{path}: derive __version__ from metadata for {name}")
        yield path.parent.name


def check_metadata(raw, project):
    metadata = BytesParser().parsebytes(raw)
    if (normalize(metadata["Name"]), metadata["Version"]) != (
        normalize(project["name"]),
        project["version"],
    ):
        raise ValueError(
            f"unexpected distribution: {metadata['Name']} {metadata['Version']}"
        )


def check_artifacts(manifest, directory):
    project = tomllib.loads(manifest.read_text(encoding="utf8"))["project"]
    wheels = list(directory.glob("*.whl"))
    sources = list(directory.glob("*.tar.gz"))
    if not wheels or len(sources) != 1:
        raise ValueError("expected wheel(s) and one sdist")
    with tarfile.open(sources[0]) as archive:
        (info,) = [
            item
            for item in archive
            if item.name.count("/") == 1 and item.name.endswith("/PKG-INFO")
        ]
        check_metadata(archive.extractfile(info).read(), project)
    modules = list(version_modules(manifest.parent, project["name"]))
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            (info,) = [
                path
                for path in archive.namelist()
                if path.endswith(".dist-info/METADATA")
            ]
            check_metadata(archive.read(info), project)
            for module in modules:
                if f"{module}/__init__.py" not in archive.namelist():
                    raise ValueError(f"missing versioned module {module}")
    print(
        f"Verified {project['name']} {project['version']} wheel and sdist, modules={modules}"
    )


def download(project, directory, target):
    url = (
        f"https://pypi.org/pypi/{normalize(project['name'])}/{project['version']}/json"
    )
    expected = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in directory.iterdir()
        if p.is_file() and not p.name.startswith(".")
    }
    for attempt in range(12):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                files = {item["filename"]: item for item in json.load(response)["urls"]}
            if expected.keys() <= files.keys():
                break
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(5)
    else:
        raise ValueError(f"missing artifacts at {url}")
    for name, digest in expected.items():
        item = files[name]
        with urllib.request.urlopen(item["url"], timeout=60) as response:
            data = response.read()
        if (
            item["digests"]["sha256"] != digest
            or hashlib.sha256(data).hexdigest() != digest
        ):
            raise ValueError(f"SHA256 mismatch for {name}")
        (target / name).write_bytes(data)
        print(f"Downloaded {name} sha256={digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--published", action="store_true")
    args = parser.parse_args()
    if args.published:
        with tempfile.TemporaryDirectory() as tmp:
            download(
                tomllib.loads(args.manifest.read_bytes().decode())["project"],
                args.directory,
                Path(tmp),
            )
            check_artifacts(args.manifest, Path(tmp))
    else:
        check_artifacts(args.manifest, args.directory)
