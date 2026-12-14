from __future__ import annotations

from collections.abc import Mapping as ABCMapping
from typing import Any, Mapping

from tigrbl_atoms.atoms.ingress.envelopes import TEMP_ENVELOPE_KEYS

from .hot_state import (
    HotCtx,
    _ensure_hot_assembled_values_view,
    _ensure_hot_in_values_view,
    _ensure_hot_virtual_in_view,
    _LAZY_MISSING,
)
from .hot_namespace_values import (
    _clear_hot_namespace_value,
    _coerce_optional_dict,
    _namespace_lazy_value,
    _NAMESPACE_READERS,
    _sync_hot_namespace_value,
)


_EMPTY_READERS = {}


class _HotNamespaceDict(dict[str, Any]):
    __slots__ = ("_kind", "_temp", "_readers")

    def __init__(
        self,
        kind: str,
        temp: "_HotTemp",
        initial: Mapping[str, Any] | None = None,
        *,
        projected=False,
    ) -> None:
        super().__init__(initial or {})
        self._kind = kind
        self._readers = _NAMESPACE_READERS.get(kind, _EMPTY_READERS)
        self._temp = temp
        if projected or not initial:
            return
        hot = temp._hot_ctx()
        if hot is not None:
            for key, value in initial.items():
                _sync_hot_namespace_value(kind, hot, key, value)

    def _lazy_value(self, key: str) -> Any:
        reader = self._readers.get(key)
        if reader is None:
            return _LAZY_MISSING
        hot = self._temp._hot_ctx()
        return reader(hot) if hot is not None else _LAZY_MISSING

    def __setitem__(self, key: str, value: Any) -> None:
        dict.__setitem__(self, key, value)
        # These are namespace-only fields. The route index still updates HotCtx.
        if key in {"binding", "status_code"} or (key == "opmeta_index" and self._kind == "dispatch"):
            return
        if self._kind == "egress" and key not in {"transport_response", "sent"}:
            return
        hot = self._temp._hot_ctx()
        if hot is not None:
            _sync_hot_namespace_value(self._kind, hot, key, value)

    def __delitem__(self, key: str) -> None:
        dict.__delitem__(self, key)
        if self._kind == "egress" and key not in {"transport_response", "sent"}:
            return
        hot = self._temp._hot_ctx()
        if hot is not None:
            _clear_hot_namespace_value(self._kind, hot, key)

    def __getitem__(self, key: str) -> Any:
        try:
            return dict.__getitem__(self, key)
        except KeyError:
            value = self._lazy_value(key)
            if value is _LAZY_MISSING:
                raise
            dict.__setitem__(self, key, value)
            return value

    def get(self, key: str, default: Any = None) -> Any:
        value = dict.get(self, key, _LAZY_MISSING)
        if value is not _LAZY_MISSING:
            return value
        if key not in self._readers:
            return default
        value = self._lazy_value(key)
        if value is _LAZY_MISSING:
            return default
        dict.__setitem__(self, key, value)
        return value

    def setdefault(self, key: str, default: Any = None) -> Any:
        existing = dict.get(self, key, _LAZY_MISSING)
        if existing is not _LAZY_MISSING:
            return existing
        self[key] = default
        return default

    def update(self, *args: Any, **kwargs: Any) -> None:
        for mapping in args:
            if isinstance(mapping, ABCMapping):
                for key, value in mapping.items():
                    self[key] = value
            else:
                for key, value in dict(mapping).items():
                    self[key] = value
        for key, value in kwargs.items():
            self[key] = value

    def pop(self, key: str, default: Any = _LAZY_MISSING) -> Any:
        if dict.__contains__(self, key):
            value = dict.pop(self, key)
            hot = self._temp._hot_ctx()
            if hot is not None:
                _clear_hot_namespace_value(self._kind, hot, key)
            return value
        if default is _LAZY_MISSING:
            raise KeyError(key)
        return default

    def __contains__(self, key: object) -> bool:
        if dict.__contains__(self, key):
            return True
        if not isinstance(key, str) or key not in self._readers:
            return False
        return self._lazy_value(key) is not _LAZY_MISSING


_LAZY_TEMP_KEYS = frozenset(TEMP_ENVELOPE_KEYS).union(
    {
        "route",
        "dispatch",
        "egress",
        "compiled_in_values_ready",
        "in_values",
        "in_present",
        "assembled_values",
        "virtual_in",
        "absent_fields",
        "used_default_factory",
        "in_invalid",
        "in_errors",
        "in_coerced",
    }
)


class _HotTemp(dict[str, Any]):
    __slots__ = ("_deferred", "_views")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._deferred = None
        self._views = None

    def defer_defaults(self, factories):
        """Register isolated scratch defaults on a freshly validated invocation."""
        self._deferred = factories

    def pending_defaults(self, factories, first, second):
        """Both defaults are untouched, including by direct mapping writes."""
        return (
            self._deferred is factories
            and not dict.__contains__(self, first)
            and not dict.__contains__(self, second)
        )

    def _materialize(self):
        factories = self._deferred
        if factories is None:
            return
        self._deferred = None
        for key, factory in factories.items():
            if not dict.__contains__(self, key):
                value = (
                    self._lazy_value(key) if key in _LAZY_TEMP_KEYS else _LAZY_MISSING
                )
                dict.__setitem__(
                    self, key, factory() if value is _LAZY_MISSING else value
                )

    def __bool__(self):
        return bool(dict.__len__(self) or self._deferred)

    def __eq__(self, other):
        self._materialize()
        if isinstance(other, _HotTemp):
            other._materialize()
        return dict.__eq__(self, other)

    def __ne__(self, other):
        return not self == other

    def __iter__(self):
        self._materialize()
        return dict.__iter__(self)

    def __len__(self):
        self._materialize()
        return dict.__len__(self)

    def keys(self):
        self._materialize()
        return dict.keys(self)

    def values(self):
        self._materialize()
        return dict.values(self)

    def items(self):
        self._materialize()
        return dict.items(self)

    def copy(self):
        self._materialize()
        return dict.copy(self)

    def clear(self):
        self._deferred = None
        dict.clear(self)

    def popitem(self):
        self._materialize()
        return dict.popitem(self)

    def pop(self, key, *default):
        if self._deferred is not None and key in self._deferred:
            self._materialize()
        return dict.pop(self, key, *default)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None) -> "_HotTemp":
        if isinstance(value, cls):
            return value
        temp = cls()
        if type(value) is dict and (
            "hot_ctx" not in value or next(reversed(value)) == "hot_ctx"
        ):
            # A trailing hot context was projected by ingress already. Preserve
            # insertion order so wrapping earlier namespace keys cannot replay it.
            dict.update(temp, value)
            for key in ("route", "dispatch", "egress"):
                namespace = value.get(key)
                if isinstance(namespace, dict) and not isinstance(
                    namespace, _HotNamespaceDict
                ):
                    dict.__setitem__(
                        temp,
                        key,
                        _HotNamespaceDict(key, temp, namespace, projected=True),
                    )
        elif value:
            temp.update(value)
        return temp

    def has_input_slots(self) -> bool:
        hot = self._hot_ctx()
        return (
            hot is not None
            and hot.assembled_slot_values is not None
            and hot.assembled_slot_present is not None
            and hot.virtual_slot_values is not None
            and hot.virtual_slot_present is not None
            and not dict.__contains__(self, "assembled_values")
            and not dict.__contains__(self, "virtual_in")
        )

    def _hot_ctx(self) -> HotCtx | None:
        hot = dict.get(self, "hot_ctx")
        return hot if isinstance(hot, HotCtx) else None

    def _wrap_namespace(self, key: str, value: Any) -> Any:
        if (
            key in {"route", "dispatch", "egress"}
            and isinstance(value, dict)
            and not isinstance(value, _HotNamespaceDict)
        ):
            return _HotNamespaceDict(key, self, value)
        return value

    def _lazy_value(self, key: str) -> Any:
        if self._deferred is not None and key in self._deferred:
            self._materialize()
            return dict.__getitem__(self, key)
        if key not in _LAZY_TEMP_KEYS:
            return _LAZY_MISSING
        hot = self._hot_ctx()
        if hot is None:
            return _LAZY_MISSING
        if key in {"route", "dispatch", "egress"}:
            return _HotNamespaceDict(key, self)
        if key == "compiled_in_values_ready" and hot.compiled_input_ready:
            return True
        if key == "in_values":
            value = _ensure_hot_in_values_view(hot)
            if value is not None:
                return value
        if key == "in_present" and hot.in_present_names:
            return hot.in_present_names
        if key == "assembled_values":
            value = _ensure_hot_assembled_values_view(hot)
            if value is not None:
                return value
        if key == "virtual_in":
            value = _ensure_hot_virtual_in_view(hot)
            if value is not None:
                return value
        if key == "absent_fields" and hot.absent_fields:
            return hot.absent_fields
        if key == "used_default_factory" and hot.used_default_factory:
            return hot.used_default_factory
        if key == "in_invalid" and hot.compiled_in_invalid is not None:
            return hot.compiled_in_invalid
        if key == "in_errors" and hot.compiled_in_errors is not None:
            return [dict(error) for error in hot.compiled_in_errors]
        if key == "in_coerced" and hot.compiled_in_coerced:
            return hot.compiled_in_coerced
        return hot.envelope_value("temp", key, _LAZY_MISSING)

    def __setitem__(self, key: str, value: Any) -> None:
        if key in {"route", "dispatch", "egress"}:
            value = self._wrap_namespace(key, value)
        dict.__setitem__(self, key, value)
        if key not in TEMP_ENVELOPE_KEYS:
            return
        hot = self._hot_ctx()
        if hot is not None:
            hot.set_envelope_value("temp", key, value)

    def update(self, *args: Any, **kwargs: Any) -> None:
        for mapping in args:
            if isinstance(mapping, ABCMapping):
                for key, value in mapping.items():
                    self[key] = value
            else:
                for key, value in dict(mapping).items():
                    self[key] = value
        for key, value in kwargs.items():
            self[key] = value

    def setdefault(self, key: str, default: Any = None) -> Any:
        existing = dict.get(self, key, _LAZY_MISSING)
        if existing is not _LAZY_MISSING:
            return existing
        if self._deferred is not None and key in self._deferred:
            self._materialize()
            return dict.__getitem__(self, key)
        value = self._wrap_namespace(key, default)
        dict.__setitem__(self, key, value)
        return value

    def __getitem__(self, key: str) -> Any:
        try:
            return dict.__getitem__(self, key)
        except KeyError:
            value = self._lazy_value(key)
            if value is _LAZY_MISSING:
                raise
            dict.__setitem__(self, key, value)
            return value

    def get(self, key: str, default: Any = None) -> Any:
        value = dict.get(self, key, _LAZY_MISSING)
        if value is not _LAZY_MISSING:
            return value
        if key not in _LAZY_TEMP_KEYS and (self._deferred is None or key not in self._deferred):
            return default
        value = self._lazy_value(key)
        if value is _LAZY_MISSING:
            return default
        dict.__setitem__(self, key, value)
        return value

    def __contains__(self, key: object) -> bool:
        if dict.__contains__(self, key):
            return True
        if not isinstance(key, str):
            return False
        if self._deferred is not None and key in self._deferred:
            return True
        if key not in _LAZY_TEMP_KEYS:
            return False
        return self._lazy_value(key) is not _LAZY_MISSING

    def __delitem__(self, key: str) -> None:
        if self._deferred is not None and key in self._deferred:
            self._materialize()
        dict.__delitem__(self, key)
        if key not in TEMP_ENVELOPE_KEYS:
            return
        hot = self._hot_ctx()
        if hot is not None:
            hot.set_envelope_value("temp", key, None)


__all__ = [
    "_HotNamespaceDict",
    "_HotTemp",
    "_clear_hot_namespace_value",
    "_coerce_optional_dict",
    "_namespace_lazy_value",
    "_sync_hot_namespace_value",
]
