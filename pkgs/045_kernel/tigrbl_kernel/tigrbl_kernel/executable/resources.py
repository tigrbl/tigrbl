"""Collect declared files for relocation into the native program's filesystem."""

from pathlib import Path


class NativeResources:
    def __init__(self, paths=()):
        self.members = {}
        self.aliases = {}
        for index, path in enumerate(paths):
            path = Path(path).resolve(strict=True)
            prefix = f"resource-{index}"
            if path.is_dir():
                self.members[prefix] = None
                self.aliases[str(path)] = prefix
                for member in sorted(path.rglob("*")):
                    if member.is_symlink():
                        raise ValueError(f"Native resource symlinks are unsupported: {member}")
                    self._record(member, f"{prefix}/{member.relative_to(path).as_posix()}")
            else:
                self.members[prefix] = None
                self._record(path, f"{prefix}/{path.name}")

    def _record(self, path, entry):
        if path.is_file():
            data = path.read_bytes()
        elif path.is_dir():
            data = None
        else:
            raise ValueError(f"Native resource is neither a regular file nor a directory: {path}")
        self.members[entry] = data
        self.aliases[str(path)] = entry
