"""Portable data-only graph format. No module or callable resolution from input."""

import json
from base64 import b64decode, b64encode
from dataclasses import fields, is_dataclass
from hashlib import sha256
from types import MappingProxyType

from . import bindings, framing, protocols, serialization
from .serde import SerdeMixin


class PortableSpecs:
    """Freeze an app's allowlist of exact spec types before reading descriptors."""

    def __init__(self, extensions=None):
        classes = {}
        for module in (serialization, framing, protocols, bindings):
            group = module.__name__.rsplit(".", 1)[1]
            for name, cls in vars(module).items():
                if (
                    name.startswith("_")
                    or not isinstance(cls, type)
                    or not is_dataclass(cls)
                    or not issubclass(cls, SerdeMixin)
                ):
                    continue
                classes[f"tigrbl.{group}.{name}@1"] = cls
        for key, cls in (extensions or {}).items():
            if (
                key.startswith("tigrbl.")
                or "@" not in key
                or not isinstance(cls, type)
                or not is_dataclass(cls)
                or not issubclass(cls, SerdeMixin)
                or cls in classes.values()
            ):
                raise ValueError("invalid extension ID or type")
            classes[key] = cls
        self.types = MappingProxyType(classes)
        self.ids = MappingProxyType({cls: name for name, cls in classes.items()})

    def _serialize(self, value):
        if type(value) in self.ids:
            return {
                "type": self.ids[type(value)],
                "fields": {
                    f.name: self._serialize(getattr(value, f.name))
                    for f in fields(value)
                    if f.init
                },
            }
        if isinstance(value, bytes):
            return {"bytes": b64encode(value).decode("ascii")}
        if isinstance(value, tuple):
            return [self._serialize(v) for v in value]
        if value is None or type(value) in (str, bool, int, float):
            return value
        raise ValueError(f"unsupported portable value {type(value).__name__}")

    def _restore(self, value):
        if isinstance(value, list):
            return tuple(self._restore(v) for v in value)
        if not isinstance(value, dict):
            return value
        if set(value) == {"bytes"}:
            return b64decode(value["bytes"], validate=True)
        if set(value) != {"type", "fields"} or value["type"] not in self.types:
            raise ValueError("unknown portable descriptor")
        cls = self.types[value["type"]]
        data = value["fields"]
        if not isinstance(data, dict) or data.keys() != {
            f.name for f in fields(cls) if f.init
        }:
            raise ValueError("unexpected descriptor fields")
        return cls(**{k: self._restore(v) for k, v in data.items()})

    def dumps(self, spec):
        return json.dumps(
            {"schema": 1, "root": self._serialize(spec)},
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )

    def loads(self, payload):
        doc = json.loads(payload)
        if (
            not isinstance(doc, dict)
            or doc.keys() != {"schema", "root"}
            or doc["schema"] != 1
        ):
            raise ValueError("unsupported portable schema")
        value = self._restore(doc["root"])
        if type(value) not in self.ids:
            raise ValueError("root must be a spec")
        return value

    def fingerprint(self, spec):
        return sha256(self.dumps(spec).encode()).hexdigest()
