"""Linux CPython experiment. Compile only function bodies from a live closure group."""

import ast
import asyncio
import inspect
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import textwrap


def construct():
    count = 0

    def change(amount=1, *, scale=1):
        nonlocal count
        count += amount * scale
        return count

    def read():
        return count

    async def stream():
        for i in range(3):
            yield count + i

    async def invoke(callback, items):
        try:
            return [callback(item) async for item in items]
        except ValueError as exc:
            return str(exc)

    return change, read, stream, invoke


def exercise(group):
    change, read, stream, invoke = group

    def reject(value):
        raise ValueError(f"rejected {value}")

    async def run():
        return [read(), change(), change(2, scale=3), read(),
                await invoke(str, stream()), await invoke(reject, stream())]

    return asyncio.run(run())


def extract(group):
    # Probe only. Require a single shared environment with integer state.
    cells = {}
    bodies = []
    for fn in group:
        for name, cell in zip(fn.__code__.co_freevars, fn.__closure__ or (), strict=True):
            if cells.setdefault(name, cell) is not cell or type(cell.cell_contents) is not int:
                raise ValueError("unsupported probe environment")
        bodies.append(textwrap.dedent(inspect.getsource(fn)))
    source = f"def bind({', '.join(cells)}):\n"
    source += textwrap.indent("\n".join(bodies), "    ")
    source += "    return " + ", ".join(fn.__name__ for fn in group) + "\n"
    ast.parse(source)
    return source, [cell.cell_contents for cell in cells.values()]


def probe(backend):
    group = construct()
    group[0](37)
    source, state = extract(group)
    expected = exercise(group)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        ext = "unit" + sysconfig.get_config_var("EXT_SUFFIX")
        (work / "unit.py").write_text(source)
        if backend == "cython":
            commands = [
                [sys.executable, "-m", "cython", "-3", "unit.py"],
                ["cc", "-Os", "-shared", "-fPIC", "-I", sysconfig.get_path("include"),
                 "unit.c", "-o", ext],
            ]
        else:
            commands = [[sys.executable, "-m", "nuitka", "--module", "--jobs=2",
                         "--no-pyi-file", "--quiet", "unit.py"]]
        for command in commands:
            subprocess.run(command, cwd=work, check=True)
        binary = work / ext
        (work / "unit.py").unlink()
        # A clean interpreter receives only the extension and captured cell values.
        script = ("import sys, asyncio, json\nsys.path.insert(0, '.')\nimport unit\n"
                  + inspect.getsource(exercise)
                  + f"\nprint(json.dumps(exercise(unit.bind(*{state!r}))))")
        result = subprocess.check_output([sys.executable, "-I", "-S", "-c", script], cwd=work)
        actual = json.loads(result)
        if actual != expected:
            raise AssertionError((expected, actual))
        print(json.dumps(dict(backend=backend, bytes=binary.stat().st_size, result=actual)))


if __name__ == "__main__":
    probe(sys.argv[1])
