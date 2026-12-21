"""Classify the PR merge diff. Unknown or shared inputs require full validation."""

import json
import os
import re
import subprocess
import tomllib
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit


def is_document(path):
    return path == Path("README.md") or (
        path.parts[0] in {"docs", "pkgs"} and path.suffix == ".md"
    )


def is_asset(path):
    return path.as_posix().startswith(("assets/", "docs/assets/")) and path.suffix in {
        ".png",
        ".jpg",
        ".jpeg",
        ".svg",
        ".webp",
        ".gif",
    }


def validate_docs(paths):
    import xml.etree.ElementTree as ET

    for path in paths:
        if is_asset(path):
            if path.suffix == ".svg":
                if ET.parse(path).getroot().tag.split("}")[-1] != "svg":
                    raise ValueError(f"Invalid SVG: {path}")
            else:
                from PIL import Image

                with Image.open(path) as image:
                    image.verify()
        if not is_document(path):
            continue
        text = re.sub(r"(?ms)^```.*?^```[^\n]*", "", path.read_text(encoding="utf-8"))
        for target in re.findall(r"""(?:\]\(|(?:href|src)=["'])([^"'\s)]+)""", text):
            url = urlsplit(target)
            if url.scheme or url.netloc or not url.path:
                continue
            local = unquote(url.path)
            file = (
                Path(local.lstrip("/"))
                if local.startswith("/")
                else path.parent / local
            )
            if not file.resolve().is_relative_to(Path.cwd()) or not file.exists():
                raise ValueError(f"{path}: broken relative link {target}")


def select(paths, packages):
    if not paths or any(not path.is_file() or path.is_symlink() for path in paths):
        return "full", []
    changed = {p for p in paths if not is_document(p) and not is_asset(p)}
    if not changed:
        return "docs", []
    if all(p.parts[0] == "tests" and p.match("test_*.py") for p in changed):
        return "tests", sorted(p.as_posix() for p in changed)

    roots = {}
    reverse = defaultdict(set)
    for package in packages:
        name = package["name"]
        if "editable" in package["source"]:
            roots[Path(package["source"]["editable"])] = name
        deps = list(package.get("dependencies", []))
        for group in ("dev-dependencies", "optional-dependencies"):
            for extra in package.get(group, {}).values():
                deps.extend(extra)
        for dep in deps:
            reverse[dep["name"]].add(name)

    selected = set()
    sources = set()
    for path in changed:
        root = next((parent for parent in path.parents if parent in roots), None)
        if root is None or path.suffix != ".py":
            return "full", []
        selected.add(roots[root])
        if path.relative_to(root).parts[0] != "tests":
            sources.add(roots[root])
    visited = set()
    while sources:
        name = sources.pop()
        visited.add(name)
        selected.update(reverse[name])
        sources.update(reverse[name] - visited)
    matrix = [
        {"package": name, "path": (root / "pyproject.toml").as_posix()}
        for root, name in sorted(roots.items())
        if name in selected
    ]
    if not matrix or len(matrix) > 256:
        return "full", []
    return "packages", matrix


def package_jobs(targets):
    """Use idle slots for small PRs without expanding large release matrices."""
    if len(targets) > 2:
        return targets
    jobs = []
    for target in targets:
        if (Path(target["path"]).parent / "tests").is_dir():
            jobs.extend(dict(target, python=f"3.{minor}") for minor in range(11, 16))
        else:
            jobs.append(target)
    return jobs


def main():
    base = os.environ["BASE_SHA"]
    raw = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", base, "HEAD"]
    )
    paths = [Path(os.fsdecode(p)) for p in raw.split(b"\0") if p]
    with open("uv.lock", "rb") as stream:
        mode, targets = select(paths, tomllib.load(stream)["package"])
    validate_docs([p for p in paths if p.is_file() and not p.is_symlink()])
    print(f"Validation scope: {mode}, targets: {targets}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"mode={mode}", file=output)
        if mode == "packages":
            print("packages=" + json.dumps({"include": package_jobs(targets)}), file=output)
        if mode == "tests":
            print("tests=" + json.dumps(targets), file=output)


if __name__ == "__main__":
    main()
