"""Export-only cache reader for the exact target interpreter."""

from ctypes import PyDLL, c_int, c_ssize_t, py_object
from functools import lru_cache
from pathlib import Path
import subprocess
import sysconfig
from tempfile import TemporaryDirectory


@lru_cache(maxsize=1)
def reader(compiler):
    with TemporaryDirectory() as directory:
        library = Path(directory) / "read_cache.so"
        subprocess.run([
            compiler, "-std=c99", "-shared", "-fPIC", "-DTGPKHOT_SNAPSHOT",
            "-I", sysconfig.get_path("include"), str(Path(__file__).with_suffix(".c")),
            "-o", str(library),
        ], check=True)
        # PyDLL holds the GIL for the entire snapshot and translates C errors.
        read = PyDLL(str(library)).snapshot_cache
        read.argtypes = [py_object, py_object, c_ssize_t, c_int]
        read.restype = py_object
        return read


def snapshot(value, size, typed, compiler):
    hits, misses, separator, items = reader(compiler)(
        value, value.__wrapped__, -1 if size is None else size, typed)
    rows = []
    for i in range(0, len(items), 2):
        key = items[i]
        index = -1
        if type(key) is tuple:
            index = next((j for j, obj in enumerate(key) if obj is separator), -1)
            if index >= 0:
                key = (*key[:index], None, *key[index + 1:])
        rows.append((key, items[i + 1], index))
    return hits, misses, tuple(rows)
